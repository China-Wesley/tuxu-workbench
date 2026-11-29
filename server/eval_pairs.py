"""Two independent production sessions on identical frozen inputs, with a sealed A/B assignment."""
import re
import secrets
from concurrent.futures import ThreadPoolExecutor

import production
from stage_settings import archived_skill, evaluation_model, model_choice, read_json
from store import DATA, db, get, now, put, require, rows
from workflow import candidates, category_path, job, submit

RUNS = "production_eval_runs"
CASES = "production_eval_cases"
SPECS = "production_eval_pair_specs"
SELECTOR = production.SELECTOR
FAMILIES = {
    production.ORCHESTRATOR: "内容生产编排",
    SELECTOR: "Jev 类目与模板选择",
    production.RENDERER: "单卡图文生成",
}
STATUS = {
    "queued": "等待执行", "starting": "启动独立创作会话", "planning": "选择素材模板",
    "drafting": "撰写笔记和图层文案", "imaging": "制作封面", "finishing": "校验并保存图文",
    "review": "产物已完成", "needs_info": "产物待复核", "no_match": "未匹配到模板", "failed": "执行失败", "interrupted": "执行中断",
}
READY = {"review", "needs_info", "no_match"}
STOPPED = {"failed", "interrupted"}
VOTES = {"A", "B", "tie", "neither"}
pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="evaluation-arm")


def skill_families(families=FAMILIES):
    directory = DATA / "evaluation/runs/.versions"
    catalog = read_json(directory / "imports.json", {}).get("skills", [])
    groups = {name: [] for name in families}
    for _,row in sorted(enumerate(catalog,1),key=lambda item:item[1].get("number",item[0])):
        family = row.get("name")
        file = directory / "skills" / row["id"] / "SKILL.md"
        if not file.is_file():
            continue
        if not family:
            match = re.search(r"^name:\s*([^\n]+)", file.read_text(), re.M)
            family = match[1].strip().strip("'\x22") if match else None
        if family in groups:
            versions = groups[family]
            number = len(versions) + 1
            versions.append(dict(id=row["id"], number=number, label=f'V{number} · {row.get("note") or family}'))
    return [dict(name=name, title=families[name], latest=entries[-1]["id"] if entries else "builtin",
                 versions=list(reversed(entries))+[dict(id="builtin",label="工作台内置版本")])
            for name, entries in groups.items()]


def template_selection(value):
    if value is None:
        return None
    require(isinstance(value, dict), "请选择本次评测的模板方式")
    if value == {"mode":"auto"}:
        return value
    require(value.get("mode")=="manual" and not set(value)-{"mode","templateId","revision"}
            and isinstance(value.get("templateId"),str) and 0<len(value["templateId"])<=150,
            "请为两组选择同一个模板")
    require(value.get("revision") is None or type(value["revision"]) is int, "模板版本无效")
    return value


def manual_templates(c, case):
    saved = case.get("template")
    catalog = {t["id"]:t for t in rows(c,"templates")}
    if saved:
        catalog[saved["id"]] = saved
    customer = case["customer"]
    return sorted(candidates(customer,catalog.values()),key=lambda t:category_path(t)!=category_path(customer))


def validate_spec(value, render_only=False):
    require(isinstance(value, dict) and not set(value)-{"skills", "configVersion", "modelConfig"}, "评测组设置无效")
    chosen = value.get("skills", {})
    require(isinstance(chosen, dict) and not set(chosen)-FAMILIES.keys(), "只能选择内容生产涉及的 Skill")
    require(all(isinstance(v,str) and (v in ("builtin","current") or re.fullmatch(r"skill-[a-f0-9]{64}",v))
                for v in chosen.values()), "Skill 版本编号无效")
    config = value.get("configVersion")
    require(config is None or (isinstance(config,str) and re.fullmatch(r"config-[a-f0-9]{64}",config)), "生产配置版本无效")
    names = [production.RENDERER] if render_only else FAMILIES
    require(not render_only or set(chosen)<=set(names),"固定模板评测只需选择单卡图文生成 Skill")
    record = {"skills": {name: chosen.get(name,"current") for name in names}, "configVersion": config}
    if value.get("modelConfig") is not None:
        require(not config,"每组只能选用一套模型设置")
        record["modelConfig"] = model_choice(value["modelConfig"])
    return record


def normalize(arms, render_only=False):
    require(isinstance(arms, dict) and set(arms)=={"control","experiment"}, "请分别选择对照组和实验组的 Skill")
    return {role: validate_spec(value,render_only) for role,value in arms.items()}


def freeze_arm(selection, latest):
    cfg = evaluation_model(DATA, "content", selection.get("modelConfig"), selection["configVersion"])
    snapshots = {}
    for name, version in selection["skills"].items():
        if version=="current":
            version=latest[name]
        if version!="builtin":
            archived = archived_skill(DATA, version, name)
            body, ref = archived["instructions"], dict(name=name,sha256=archived["skill_sha256"],version=version)
        else:
            body, ref = production.skill(name)
        snapshots[name] = [body, ref]
    body, ref = snapshots[production.RENDERER]
    # Explicitly freeze the default Codex renderer too. A later activation cannot change this run.
    render_config = {**cfg,
                     "instructions":body, "skill_sha256":ref["sha256"],
                     "skill_id":ref.get("version") or "builtin"}
    return dict(snapshots=snapshots,renderConfig=render_config)


def create(c, key, case, choices, selection=None):
    render_only = selection is not None and selection["mode"]=="manual"
    template = case.get("template") if selection is None else None
    if render_only:
        template = next((t for t in manual_templates(c,case) if t["id"]==selection["templateId"]),None)
        require(template,"所选模板不在该客户的可用模板中，请重新选择",422)
        require("revision" not in selection or template.get("detailRevision")==selection["revision"],
                "所选模板已更新，请重新打开评测并确认版本",409)
    available = candidates(case["customer"],[template] if template else rows(c,"templates"))
    if template and not render_only:
        available=[t for t in available if category_path(t)==category_path(case["customer"])]
    require(available,"当前用例没有可选模板，请补齐模板后执行",422)
    latest = {row["name"]:row["latest"] for row in skill_families()}
    order = ["control","experiment"]
    secrets.SystemRandom().shuffle(order)
    specs = {label: dict(role=role, **freeze_arm(choices[role],latest)) for label,role in zip("AB",order)}
    if render_only:
        require(len({(s["renderConfig"]["provider"],s["renderConfig"]["model"]) for s in specs.values()})==1,
                "固定模板评测的两组须使用相同模型")
    put(c,SPECS,dict(id=key,choices=choices,templateSelection=selection,candidates=available,arms=specs,
                     knowledge=production.content_knowledge.snapshot(DATA,case["customer"],case["brief"])))
    created=now()
    # Submission IDs are blind labels. Neither list order nor task IDs encode the group.
    arms = {label:dict(stage="queued",events=[event("queued",created)]) for label in "AB"}
    summary = dict(mode="manual",templateId=template["id"],name=template["name"],revision=template.get("detailRevision")) if template else dict(mode="auto")
    return put(c,RUNS,dict(id=key,case_id=case["id"],type="content",mode="paired",templateSelection=summary,
                          title=case["title"],created=created,arms=arms))


def event(stage, at=None, label=None):
    return dict(time=at or now(),stage=stage,label=label or STATUS.get(stage,stage))


def set_arm(key, label, stage, **changes):
    with db(True) as c:
        run=get(c,RUNS,key)
        arm=run["arms"][label]
        if stage!="tracking" and arm["stage"]!=stage:
            arm["events"].append(event(stage))
        arm.update(stage=stage,**changes)
        put(c,RUNS,run)


def launch(key, label):
    try:
        with db() as c:
            run=get(c,RUNS,key)
            arm=run["arms"][label]
            if arm.get("jobIds") or arm["stage"] not in ("queued","starting"):
                return
            specs=get(c,SPECS,key)
            case=get(c,CASES,run["case_id"])
        set_arm(key,label,"starting",error=None)
        selected=specs["arms"][label]
        params=dict(requestId=key+"-"+label,count=1,customerId=case["customer"]["id"],brief=case["brief"])
        selection=specs.get("templateSelection")
        manual=selection["mode"]=="manual" if selection else bool(case.get("template"))
        template=specs["candidates"][0] if manual else None
        if template:params["templateId"]=template["id"]
        receipt=submit(params,True,case_input={**case,"template":template,"renderOnly":bool(selection and manual),
                       "candidates":specs["candidates"],"knowledge":specs.get("knowledge",{}),"evaluationRunId":key},
                       config_snapshot=selected["renderConfig"],
                       orchestration_snapshot=selected["snapshots"].get(production.ORCHESTRATOR),
                       selection_snapshot=selected["snapshots"].get(SELECTOR))
        set_arm(key,label,"tracking",**receipt)
    except Exception as exc:
        set_arm(key,label,"failed",error=str(exc)[:1000])


def schedule(run):
    for label, arm in run["arms"].items():
        if arm["stage"] in ("queued","starting") and not arm.get("jobIds"):
            pool.submit(launch,run["id"],label)


def outcome(j):
    result = j.get("result") or {}
    plan = j.get("plan") or {}
    revision = j.get("copyRevision") or next(iter(reversed(plan.get("copyRevisions") or [])),None)
    template = j.get("template") or {}
    draft = (j.get("draftCheckpoint") or {}).get("plan") or {}
    output = dict(note=plan.get("note") or draft.get("note"),draftPreview=bool(draft.get("note") and not plan.get("note")),
                  image=result.get("image"), images=result.get("images") or ([result["image"]] if result.get("image") else []), templateName=j.get("templateName"),
                  templateImage=template.get("renderSpec",{}).get("source"),
                  category=(j.get("categorySelection") or {}).get("path"), sensitive=result.get("sensitiveCheck"),
                  missing=result.get("missing"),mismatches=[x for x in result.get("checks",[]) if x["match"] is not True],
                  reviewIssues=plan.get("reviewIssues") or [],copyRevision=revision,
                  layoutIssues=result.get("layoutIssues") or [],sensitiveRepair=result.get("sensitiveRepair"))
    output["templateImages"] = [page["renderSpec"]["source"] for page in template.get("pages",[]) if page.get("renderSpec",{}).get("source")]
    if not output["templateImages"] and output["templateImage"]:
        output["templateImages"] = [output["templateImage"]]
    if result:
        output["checks"] = {"封面与文稿齐全": bool(output["image"] and output["note"]),
                            "图层文字校验通过": not output["mismatches"], "无需补充资料": not output["missing"],
                            "禁用词核验完成": (output["sensitive"] or {}).get("status") in ("未命中","无词表")}
        if "reviewIssues" in plan or revision:
            output["checks"]["文稿字段核验"] = not output["reviewIssues"]
        if "layoutIssues" in result:
            output["checks"]["图层排版核验"] = not output["layoutIssues"]
    return output


def model_steps(c, session, job_id):
    # A blind comparison can expose actual turn boundaries without exposing model
    # names, replies, version IDs, tools' arguments, session IDs or group settings.
    steps = {"directive": ("planning","制卡指令"), "draft": ("drafting","备稿"),
             "repair-copy": ("drafting","定向修订"), "audit": ("drafting","事实核对"),
             "image": ("imaging","生成封面"), "result": ("finishing","校样回写")}
    tasks = {name+":"+job_id: value for name,value in steps.items()}
    marks = {"start": "开始", "finish": "已返回", "error": "调用中断"}
    slots = ",".join("?" for _ in tasks)
    found = c.execute(f"""SELECT at,task,kind FROM cli_events WHERE session=?
                          AND task IN ({slots}) AND kind IN ('start','finish','error') ORDER BY id""",
                      (session,*tasks))
    return [event(tasks[task][0],at,tasks[task][1]+" · "+marks[kind]) for at,task,kind in found]


def actual_skills(j, frozen=None):
    refs = j.get("skills",[])
    if j.get("status")=="no_match":
        refs=[r for r in refs if r.get("name")!=production.RENDERER]
    # A manually specified template bypasses Jev. Do not attribute work to it.
    if (j.get("categorySelection") or {}).get("provider")=="手动指定模板":
        refs = [r for r in refs if r.get("name")!=SELECTOR]
    output=[]
    for ref in refs:
        name=ref.get("name")
        expected=(frozen or {}).get(name)
        # Production may represent builtin renderer as a configured 'builtin' skill_id.
        version=ref.get("version") or (expected[1].get("version") if expected and expected[1]["sha256"]==ref.get("sha256") else None)
        version=version if version and version!="builtin" else None
        output.append(dict(name=name,sha256=ref.get("sha256"),version=version,label=version or "项目内置版本"))
    return output


def view(c,run,detail=False):
    revealed=bool(run.get("choice"))
    all_specs=get(c,SPECS,run["id"])["arms"] if detail and revealed else {}
    out={k:run[k] for k in ("id","case_id","type","mode","title","created")}
    if "templateSelection" in run:
        out["templateSelection"]=run["templateSelection"]
    public=[]
    for label,arm in run["arms"].items():
        j=job(c,arm["jobIds"][0]) if arm.get("jobIds") else {}
        stage=j.get("status",arm["stage"])
        progress=j.get("progress") if stage not in READY|STOPPED else None
        item=dict(label=label,stage=stage,progress=progress or STATUS.get(stage,stage))
        if stage=="no_match":
            category=(j.get("categorySelection") or {})
            selection=(j.get("selection") or {})
            item["progress"]="未匹配到合适的类目" if category.get("choice")=="UNSUITABLE" else "未匹配到合适的模板"
            item["selectionOutcome"]=dict(category=category.get("path"), candidateCount=sum(k!="UNSUITABLE" for k in selection.get("options",{})))
        if detail:
            history=list(arm.get("events",[]))
            for e in j.get("events",[]):
                if e["status"]=="failed" and e.get("progress") in ("Jev 判断本轮没有合适的内容类目","Jev 判断该类目中没有合适的模板"):
                    label_text="未匹配到合适的类目" if "内容类目" in e["progress"] else "未匹配到合适的模板"
                    history.append(event("no_match",e["at"],label_text))
                    continue
                text=e.get("progress") if revealed or e["status"] not in STOPPED else None
                if e["status"]=="no_match":
                    text=item["progress"]
                history.append(event(e["status"],e["at"],text))
            if j and (not history or history[-1]["stage"]!=stage or history[-1]["label"]!=item["progress"]):
                history.append(event(stage,j.get("updated"),item["progress"]))
            if j and arm.get("sessionId"):
                history.extend(model_steps(c,arm["sessionId"],j["id"]))
                history.sort(key=lambda e:e["time"])
            error=j.get("error") or arm.get("error")
            if error and not revealed:
                # Provider exceptions can name the chosen model or the frozen skill version.
                error=STATUS.get(stage,"本次调用中断") if stage in STOPPED else None
            item.update(events=history,error=error,**outcome(j))
            if revealed:
                spec=all_specs[label]
                item.update(role=spec["role"],skills=actual_skills(j,spec["snapshots"]),
                            modelConfig={k:spec["renderConfig"][k] for k in ("id","number","provider","model") if k in spec["renderConfig"]},
                            sessionId=arm.get("sessionId"),drawId=arm.get("drawId"),
                            categorySelection=j.get("categorySelection"),selection=j.get("selection"),
                            focus=(j.get("directive") or {}).get("focus"))
        public.append(item)
    states={arm["stage"] for arm in public}
    if revealed:
        stage="reviewed"
        out.update({k:run[k] for k in ("choice","verdict","reviewNote","reviewedAt","fieldChoices")})
    elif states<=READY:stage="review"
    elif states<=READY|STOPPED:stage="failed"
    elif states=={"queued"}:stage="queued"
    else:stage="running"
    out.update(stage=stage,progress={"review":"等待 A/B 盲评","reviewed":"已提交盲评","failed":"执行停止，请查看各组进度",
                                   "running":"正在执行两组内容生产","queued":"两组已排队"}[stage])
    if detail:out["arms"]=public
    return out


def review(c, run, body):
    choice=body.get("choice")
    require(isinstance(choice,str) and choice in VOTES,"请选择 A、B、持平或均不通过")
    note=body.get("note","")
    require(isinstance(note,str) and len(note)<=4000,"意见须为四千字内文本")
    note=note.strip()
    require(choice!="neither" or note,"两份均不通过时请填写原因")
    fields=body.get("fieldChoices",{})
    require(isinstance(fields,dict) and not set(fields)-{"title","body","tags","image"} and
            all(isinstance(v,str) and v in VOTES for v in fields.values()),"分项盲评选择无效")
    if run.get("choice"):
        require(run["choice"]==choice and run["reviewNote"]==note and run.get("fieldChoices",{})==fields,
                "已揭盲的评审不可改票",409)
        return
    require(view(c,run)["stage"]=="review","请等待两组执行结束后再评审",409)
    for label,arm in run["arms"].items():
        j=job(c,arm["jobIds"][0])
        if j["status"]=="no_match":
            require(choice not in (label,"tie") and not fields,"未匹配模板的一组没有可比较的图文，请选择有产出的一组或均不通过",422)
            continue
        card=outcome(j)
        require(not card["draftPreview"] and card["image"] and card["note"] and card["note"].get("body"),"两组图文必须齐全",409)
    run.update(choice=choice,verdict={"A":"选 A","B":"选 B","tie":"持平","neither":"均不通过"}[choice],
               reviewNote=note,fieldChoices=fields,reviewedAt=now())
    put(c,RUNS,run)


def retry(key,label,workspace_route):
    require(label in ("A","B"),"请选择需要继续执行的作品")
    with db(True) as c:
        run=get(c,RUNS,key)
        arm=run["arms"][label]
        require(not run.get("choice"),"已结束的评测不可重试",409)
        job_id=(arm.get("jobIds") or [None])[0]
        stage=job(c,job_id)["status"] if job_id else arm["stage"]
        require(stage in STOPPED,"仅失败或中断的一组可以重试",409)
        if not job_id:
            arm.update(stage="queued",error=None)
            arm["events"].append(event("queued",label="已重新排队"))
            put(c,RUNS,run)
    if job_id:workspace_route("/api/workspace/jobs/"+job_id+"/retry",{})
    else:pool.submit(launch,key,label)
    return {"id":key}
