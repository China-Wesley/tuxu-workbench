"""Workbench-native cases. Generation uses the same production functions as the studio."""
import hashlib
import json
import re
from concurrent.futures import ThreadPoolExecutor, as_completed

import eval_pairs

from production import skill
from template_pages import REF as TEMPLATE_LAYER_REF
from stage_settings import TEMPLATE_SKILL, archived_skill, evaluation_model, model_choice
from store import DATA, Problem, db, dump, get, now, put, require, rows
from workflow import candidates, category_path, job, submit

CASES = "production_eval_cases"
RUNS = "production_eval_runs"
executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="evaluation")


def case_summary(case):
    source = case.get("customer") or case.get("material")
    return {k: case[k] for k in ("id", "type", "title", "created")} | {
        "source": source.get("name") or source.get("title"),
        "audience": source.get("facts",{}).get("目标受众",""),
        "category": category_path(source), "brief": case.get("brief"),
        "template": (case.get("template") or {}).get("name"),
        "cover": (case.get("material") or {}).get("images", [None])[case.get("page", 0)],
        "page": case.get("page"),
        "pages": case.get("pages",[case["page"]] if "page" in case else []),
    }


def case_detail(case):
    detail = case_summary(case)
    if case["type"] == "content":
        detail["customer"] = case["customer"]
        detail["templateId"] = (case.get("template") or {}).get("id")
    else:
        detail["material"] = case["material"]
    return detail


def create_case(c, body, material=None):
    kind = body.get("type")
    title = str(body.get("title") or "").strip()
    require(kind in ("content", "template"), "请选择内容生产或模板制作")
    if kind == "content":
        customer = get(c, "customers", body.get("customerId"))
        brief = str(body.get("brief") or "").strip()
        require(0 < len(brief) <= 10000, "请输入创作要求，最多一万字")
        template = None
        if body.get("templateId"):
            template = get(c, "templates", body["templateId"])
            require(candidates(customer, [template]) and category_path(customer) == category_path(template),
                    "指定模板须符合工作台的客户类目和原笔记来源要求")
        source = dict(customer=customer, brief=brief, template=template)
        title = title or customer["name"]
    else:
        m = material or get(c, "materials", body.get("materialId"))
        total = len(m.get("images", []))
        selected = body.get("pages", [body["page"]] if "page" in body else list(range(total)))
        require(isinstance(selected,list) and selected and all(type(i) is int and 0<=i<total for i in selected)
                and len(set(selected))==len(selected),"请选择已有且不重复的素材页")
        source = dict(material=m, page=selected[0])
        if len(selected)>1:
            source["pages"]=selected
        title = title or m["title"]
    require(len(title) <= 160, "用例名称最多 160 字")
    case = dict(type=kind, title=title, **source)
    key = "pc-" + hashlib.sha256(json.dumps(case, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:32]
    existing = c.execute("SELECT data FROM objects WHERE kind=? AND id=?", (CASES, key)).fetchone()
    return json.loads(existing[0]) if existing else put(c, CASES, dict(case, id=key, created=now()))


def inputs(c):
    templates = rows(c, "templates")
    return {
        "skillFamilies":eval_pairs.skill_families(),
        "templateSkillFamily":eval_pairs.skill_families({TEMPLATE_SKILL:"模板制作"})[0],
        "modelDefaults":{stage:evaluation_model(DATA,stage) for stage in ("content","template")},
        "customers": [dict(id=x["id"], name=x["name"], templates=[
            dict(id=t["id"], name=t["name"]) for t in candidates(x, templates)
            if category_path(x) == category_path(t)]) for x in rows(c, "customers")],
        "materials": [dict(id=m["id"], name=m["title"], pages=len(m["images"]))
                      for m in rows(c, "materials") if m.get("images")],
    }


def update(key, **changes):
    with db(True) as c:
        return put(c, RUNS, get(c, RUNS, key) | changes)


def analyze_selected_pages(run, material, page_numbers, analyses, analyze):
    pending = [page for page in page_numbers if str(page) not in analyses]
    if not pending:
        return
    engine = run.get("engine", "local")
    options = {"config_snapshot": run.get("configSnapshot")} if engine == "codex" else {}

    def checkpoint():
        update(run["id"], stage="analyzing", progress=f"整套拆层 · 已完成 {len(analyses)}/{len(page_numbers)} 页",
               analysisPages=analyses, analysisId=analyses.get(str(page_numbers[0])))

    checkpoint()
    failures = {}
    with ThreadPoolExecutor(max_workers=min(len(pending), 3), thread_name_prefix="template-page") as pool:
        futures = {}
        for page in pending:
            request = {"materialId": material["id"], "page": page, "engine": engine}
            futures[pool.submit(analyze, request, snapshot=material, **options)] = page
        for future in as_completed(futures):
            page = futures[future]
            try:
                analyses[str(page)] = future.result()["analysisId"]
            except Exception as exc:
                failures[page] = str(exc)[:260]
            else:
                checkpoint()
    if failures:
        details = "；".join(f"原图 {page+1}：{failures[page]}" for page in pending if page in failures)
        raise Problem(f"拆层未完成 · {details}", 502)


def execute(key, analyze, rules, save_template):
    try:
        with db() as c:
            run = get(c, RUNS, key)
            case = get(c, CASES, run["case_id"])
        if case["type"] == "content":
            update(key, stage="starting", progress="启动内容生产会话")
            params = dict(requestId=key, customerId=case["customer"]["id"], count=1, brief=case["brief"])
            if case["template"]:
                params["templateId"] = case["template"]["id"]
            receipt = submit(params, True, case_input=case, config_snapshot=run.get("configSnapshot", ...),
                             orchestration_snapshot=run.get("orchestrationSnapshot"))
            update(key, stage="tracking", **receipt)
            return
        material = case["material"]
        page_numbers = case.get("pages", [case["page"]])
        analyses = dict(run.get("analysisPages", {}))
        receipts = dict(run.get("rulePages", {}))
        first = str(page_numbers[0])
        if run.get("analysisId"):
            analyses.setdefault(first, run["analysisId"])
        if run.get("ruleReceipt"):
            receipts.setdefault(first, run["ruleReceipt"])
        analyze_selected_pages(run, material, page_numbers, analyses, analyze)
        pages = []
        for i,page in enumerate(page_numbers,1):
            index = str(page)
            progress = f"第 {i}/{len(page_numbers)} 张"
            with db() as c:
                spec=get(c,"analyses",analyses[index])["spec"]
            layers = {l["id"]:{**l,"replaceable":l["kind"]=="text" or l.get("replaceable",False)} for l in spec["layers"]}
            if index not in receipts:
                update(key,stage="rules",progress=progress+" · 起草替换规则")
                receipts[index]=rules(dict(layers=list(layers.values()),note=spec["note"]),config_snapshot=run.get("configSnapshot", ...))
                update(key,rulePages=receipts,ruleReceipt=receipts[first])
            receipt=receipts[index]
            pages.append(dict(sourcePage=page,analysisId=analyses[index],layers=layers,deletedLayerIds=[],
                              replacementRules={"cover":receipt["cover"]},ruleSource="AI 草稿",
                              ruleSkill=receipt.get("ruleSkill"),ruleConfigVersion=receipt.get("configVersion")))
        shared_note=receipts[first]["note"]
        item = dict(pages[0],name=case["title"],category=material["category"],sub=material["sub"],
                    replacementRules={"cover":receipts[first]["cover"],"note":shared_note},pages=pages)
        template=save_template(dict(kind="templates",item=item),evaluation_material=material)
        specs=[p["renderSpec"] for p in template.get("pages",[])] or [template["renderSpec"]]
        checks={"保留素材原文":all(all(spec["note"][k]==material[k] for k in ("title","body","tags")) for spec in specs),
                "空字底图通过检查":all(not spec["layerQuality"]["issues"] for spec in specs),
                "所选页面齐全":len(specs)==len(page_numbers),
                "图层回放与原图一致":all(spec["replayChangedPixels"]==0 for spec in specs),
                "包含可替换图层":all(any(l["replaceable"] for l in spec["layers"]) for spec in specs),
                "两份替换规则齐全":bool(shared_note) and all(p["replacementRules"]["cover"] for p in pages),
                "规则中的图层引用有效":all(TEMPLATE_LAYER_REF.search(p["replacementRules"]["cover"]+(" "+shared_note if i==0 else ""))
                                      for i,p in enumerate(pages))}
        update(key, stage="review" if checks["空字底图通过检查"] else "needs_info", progress="等待评审", product=template, checks=checks)
    except Exception as exc:
        update(key, stage="failed", progress="执行失败", error=str(exc)[:1000])


def run_view(c, run, detail=False):
    if run.get("mode")=="paired":
        row=eval_pairs.view(c,run,detail)
        if detail:row["case"]=case_detail(get(c,CASES,run["case_id"]))
        return row
    row = {k:v for k,v in run.items() if k not in ("product","ruleReceipt","configSnapshot","orchestrationSnapshot","rulePages","analysisPages")}
    if run.get("jobIds"):
        j = job(c, run["jobIds"][0])
        row.update(stage=j["status"], progress=j.get("progress"), error=j.get("error"), skills=j.get("skills", []))
        if detail:
            row.update(selection=j.get("selection"),**eval_pairs.outcome(j))
    elif detail and run.get("product"):
        row.update(product=run["product"], ruleReceipt=run["ruleReceipt"])
    if row.get("verdict"):
        row.update(stage="reviewed",progress="已提交评审")
    if detail:
        row["case"]=case_detail(get(c, CASES, run["case_id"]))
    return row


def review_evidence(c, run_id):
    run=get(c,RUNS,run_id)
    value=run_view(c,run,True)
    require(value["stage"]=="reviewed" and run["type"]=="content","请选择已提交人工评审的内容评测",409)
    if run.get("mode")=="paired":return value
    j=job(c,run["jobIds"][0])
    value.update(arms=[dict(label="A",role="single",skills=eval_pairs.actual_skills(j),
                            sessionId=run["sessionId"],drawId=run["drawId"],**eval_pairs.outcome(j))],
                 choice=None,fieldChoices={})
    return value


def dispatch(path, body, analyze, rules, save_template, workspace_route):
    parts = path.strip("/").split("/")
    if body is None:
        with db() as c:
            if parts == ["state"]:
                return dict(cases=[case_summary(x) for x in rows(c, CASES)],
                            runs=[run_view(c,r) for r in rows(c,RUNS)])
            if parts == ["inputs"]:return inputs(c)
            if len(parts)==3 and parts[0]=="cases" and parts[2]=="templates":
                case=get(c,CASES,parts[1])
                require(case["type"]=="content","只有内容评测可以选模板")
                return dict(defaultTemplateId=(case.get("template") or {}).get("id"),templates=[
                    dict(id=t["id"], name=t["name"], revision=t.get("detailRevision"),category=category_path(t),
                         cover=t["renderSpec"].get("source"), pages=len(t.get("pages") or [t]))
                    for t in eval_pairs.manual_templates(c,case)])
            if len(parts)==2 and parts[0]=="cases":return case_detail(get(c,CASES,parts[1]))
            if len(parts)==3 and parts[0]=="runs" and parts[2]=="evidence":return review_evidence(c,parts[1])
            if len(parts)==2 and parts[0]=="runs":return run_view(c,get(c,RUNS,parts[1]),True)
    elif parts == ["cases"]:
        with db(True) as c:return case_summary(create_case(c, body))
    elif parts == ["runs"]:
        request=body.get("requestId","")
        require(isinstance(request,str) and re.fullmatch(r"[a-zA-Z0-9-]{1,80}",request),"需要有效的请求编号")
        key="pr-"+request
        with db(True) as c:
            case=get(c,CASES,body.get("caseId"))
            engine=body.get("engine","codex")
            if case["type"]=="template":
                require(engine in ("local","codex"),"请选择本机 OCR 或 Codex 视觉识别")
                require("templateSelection" not in body,"模板制作评测无需选择素材模板")
            else:
                require("engine" not in body,"图层识别方式仅用于模板制作评测")
            selection=eval_pairs.template_selection(body.get("templateSelection"))
            render_only=bool(selection and selection["mode"]=="manual")
            exists=c.execute("SELECT data FROM objects WHERE kind=? AND id=?",(RUNS,key)).fetchone()
            if exists:
                run=json.loads(exists[0])
                if run.get("mode")=="paired":
                    specs=get(c,eval_pairs.SPECS,key)
                    require(run["case_id"]==case["id"] and selection==specs.get("templateSelection")
                            and eval_pairs.normalize(body.get("arms"),render_only)==specs["choices"],
                            "请求编号已用于另一用例或实验分组",409)
                    return run_view(c,run)
                require(not body.get("arms") and run["case_id"]==case["id"] and run.get("requestedConfig")==body.get("configVersion") and run.get("requestedSkill")==body.get("skill") and run.get("requestedModel")==body.get("modelConfig") and (run.get("engine","local")==engine or ("requestedEngine" not in run and "engine" not in body)),"请求编号已用于另一用例、版本或识别方式",409)
                return run_view(c,run)
            if case["type"]=="content":
                require(not body.get("skill") and not body.get("configVersion"),"请在每一组中选择 Skill 或配置")
                run=eval_pairs.create(c,key,case,eval_pairs.normalize(body.get("arms"),render_only),selection)
            else:
                require("arms" not in body,"模板用例请使用模板评测入口")
                requested=body.get("configVersion")
                selected_model = model_choice(body.get("modelConfig"))
                config = evaluation_model(DATA,"template",selected_model,requested)
                override = body.get("skill")
                if override:
                    require(isinstance(override,dict) and override.get("name")==TEMPLATE_SKILL,"请选择模板制作 Skill")
                    version = override.get("id")
                elif requested:
                    # Support old configuration links and requests by freezing their referenced Skill.
                    from stage_settings import binding
                    saved = binding(DATA,"template",requested)
                    version = saved.get("skill_id") or "builtin"
                else:
                    version = eval_pairs.skill_families({TEMPLATE_SKILL:"模板制作"})[0]["latest"]
                if version=="builtin":
                    instructions,ref=skill(TEMPLATE_SKILL)
                    archived=dict(instructions=instructions,skill_sha256=ref["sha256"])
                else:
                    archived=archived_skill(DATA,version,TEMPLATE_SKILL)
                config.update(archived,skill_id=version)
                label=config["provider"]+" · "+config["model"]
                run=put(c,RUNS,dict(id=key,case_id=case["id"],type=case["type"],title=case["title"],
                                    stage="queued",created=now(),engine=engine,requestedEngine=body.get("engine"),requestedConfig=requested,configSnapshot=config,
                                    requestedSkill=override,requestedModel=selected_model,configLabel=label))
        if run.get("mode")=="paired":
            eval_pairs.schedule(run)
            return {"id":key,"type":"content","mode":"paired","stage":"queued","case_id":case["id"]}
        executor.submit(execute,key,analyze,rules,save_template)
        return {k:v for k,v in run.items() if k not in ("configSnapshot","orchestrationSnapshot")}
    elif len(parts)==3 and parts[0]=="runs":
        key=parts[1]
        if parts[2]=="review":
            with db(True) as c:
                run=get(c,RUNS,key)
                if run.get("mode")=="paired":
                    eval_pairs.review(c,run,body)
                    return run_view(c,run,True)
            verdict=body.get("verdict")
            note=str(body.get("note") or "").strip()
            require(verdict in ("通过","需改进") and len(note)<=4000 and (verdict!="需改进" or note),"请选择结论，需改进时请填写原因")
            with db(True) as c:
                run=get(c,RUNS,key)
                require(run_view(c,run)["stage"] in ("review","needs_info","reviewed"),"尚无可评审的产物",409)
                run.update(verdict=verdict,reviewNote=note,reviewedAt=now())
                put(c,RUNS,run)
                return run_view(c,run,True)
        if parts[2]=="retry":
            with db() as c:
                paired=get(c,RUNS,key).get("mode")=="paired"
            if paired:return eval_pairs.retry(key,body.get("label"),workspace_route)
            with db(True) as c:
                run=get(c,RUNS,key)
                require(run_view(c,run)["stage"] in ("failed","interrupted"),"仅失败或中断的任务可重试",409)
                if not run.get("jobIds"):
                    run.update(stage="queued",error=None,progress="等待执行")
                    put(c,RUNS,run)
            if run.get("jobIds"):
                workspace_route("/api/workspace/jobs/"+run["jobIds"][0]+"/retry",{})
            else:
                executor.submit(execute,key,analyze,rules,save_template)
            return {"id":key}
    raise Problem("评测接口不存在",404)


def resume(analyze, rules, save_template):
    with db(True) as c:
        # Previously imported workbench materials remain executable with their frozen input.
        for path in (DATA/"evaluation/runs/.studio/cases").glob("*/reference.json"):
            material=json.loads(path.read_bytes()).get("data",{}).get("workbenchMaterial")
            if material and material.get("images"):create_case(c,{"type":"template"},material)
        records=rows(c,RUNS)
        pending=[r["id"] for r in records if r.get("stage") in ("queued","analyzing","starting","rules")]
        paired=[r for r in records if r.get("mode")=="paired" and not r.get("choice")]
    for run in paired:
        eval_pairs.schedule(run)
    for key in pending:
        executor.submit(execute,key,analyze,rules,save_template)
