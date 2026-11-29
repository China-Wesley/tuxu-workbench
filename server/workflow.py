import copy
import hashlib
import json
import logging
import os
import re
import threading
from contextlib import ExitStack, contextmanager
from urllib.parse import urlparse

from copy_revision import DraftReview, label as copy_label, reason as copy_reason
from card_agents import ensure_card_agents
from card_agent_inputs import discard_abandoned_inputs
from codex_session import reply_object, start_production_thread
from cli_telemetry import record_event
from providers import service_key, cli, qwen, select, select_category
from production import (ORCHESTRATOR, RENDERER, SELECTOR, banned_words, check_deliverable, image_inputs,
                        selection_skill, skill, template_context, word_hits, content_knowledge)
from layers import checks, render
from stage_settings import binding
from template_pages import (assembled_result, checked_pages, image_page, page_customer, page_plan,
                            pages as template_pages, planning_template)
from store import DATA, ROOT, Problem, db, dump, get, image_path, now, put, require, rows, uid

CONTROL = threading.RLock()
LOCKS = {}
WAKE = threading.Event()


@contextmanager
def gate(key, wait):
    with CONTROL:
        lock, users = LOCKS.get(key, (threading.Lock(), 0))
        LOCKS[key] = lock, users+1
    acquired = lock.acquire(blocking=wait)
    try:
        require(acquired, "此会话正在处理另一个请求，请稍后重试", 409)
        yield
    finally:
        if acquired:
            lock.release()
        with CONTROL:
            n = LOCKS[key][1]-1
            if n:
                LOCKS[key] = lock,n
            else:
                del LOCKS[key]
ACTIVE = {"queued","planning","drafting","imaging","finishing"}
FIELDS = ("title","body","tags","image")


def identity(source):
    s = str(source or "").strip()
    return (urlparse(s).path.rstrip("/").split("/")[-1] if "://" in s else s).casefold()


def category_path(item):
    return [item["category"], *(v.strip() for v in item["sub"].split("/") if v.strip())]


def candidates(customer, templates):
    origin = {identity(customer.get(k)) for k in ("source","sourceNoteId","sourceTitle")} - {""}
    return [t for t in templates if t["category"]==customer["category"]
            and not origin.intersection({identity(t.get(k)) for k in ("sourceNoteId","sourceUrl")} | {identity(t["renderSpec"]["note"]["title"])})]


def category_paths(templates):
    return [list(path) for path in sorted({tuple(category_path(t)) for t in templates})]


def job(c, key):
    r = c.execute("SELECT data FROM jobs WHERE id=?", (key,)).fetchone()
    require(r,"找不到卡片",404)
    return json.loads(r[0])


def card_cli(j, task, prompt, *args, **options):
    agent = j.get("cardAgent")
    if agent:
        return cli(agent["threadId"], task, prompt, *args, parent_session=j["sessionId"], **options)
    return cli(j["sessionId"], task, prompt, *args, **options)


def latest_agent_cards(c, session):
    draw_id = (session or {}).get("latestDrawId")
    if not draw_id:
        return []
    rows = c.execute("""SELECT json_extract(j.data,'$.slot'),j.status,json_extract(j.data,'$.templateName'),
                               json_extract(j.data,'$.plan.note'),json_extract(j.data,'$.result.images')
                        FROM jobs j JOIN objects d ON d.id=json_extract(j.data,'$.drawId')
                        WHERE d.kind='draws' AND d.id=? AND json_extract(d.data,'$.cardExecution')='subagents'
                          AND json_extract(j.data,'$.sessionId')=? ORDER BY json_extract(j.data,'$.slot')""",
                     (draw_id, session["id"]))
    return [{"卡片": "ABC"[slot], "状态": status, "模板": template,
             "笔记": json.loads(note) if note else None, "图片": json.loads(images) if images else []}
            for slot, status, template, note, images in rows]


def save_job(j,status):
    j.update(status=status,updated=now())
    progress=j.get("error") if status=="failed" else j.get("progress")
    events=j.setdefault("events",[])
    changed=not events or (events[-1]["status"],events[-1].get("progress"))!=(status,progress)
    if changed:
        events.append({"at":j["updated"],"status":status,"progress":progress})
    with db(True) as c:
        c.execute("UPDATE jobs SET data=?,status=?,updated=? WHERE id=?",(dump(j),status,j["updated"],j["id"]))
    if changed:
        kind="error" if status in ("failed","interrupted") else "finish" if status in ("review","needs_info","no_match") else "progress"
        labels={"queued":"已排队","planning":"选类目与模板","drafting":"开始备稿","imaging":"制作封面",
                "finishing":"校验成品","review":"已完成","needs_info":"产物待复核","interrupted":"已中断","failed":"执行失败"}
        record_event(j["sessionId"],"workflow:"+j["id"],kind,"ABC"[j["slot"]]+" 卡 · "+(progress or labels.get(status,status)),run=j["id"])


def chat_message(c, sid, role, content):
    return put(c,"chat_messages",{"id":uid(),"sessionId":sid,"role":role,"content":content,"created":now()})


def finish_without_template(j):
    j.pop("error", None)
    category_declined = (j.get("categorySelection") or {}).get("choice") == "UNSUITABLE"
    j["progress"] = "Jev 未识别到合适的类目" if category_declined else "Jev 未识别到合适的模板"
    save_job(j, "no_match")


def direction_reply(sid,task,prompt,schema,valid,message):
    # A completed turn can survive an interruption before the draw/job checkpoint.
    with db() as c:
        row=c.execute("SELECT reply FROM cli_turns WHERE session=? AND task=? ORDER BY seq DESC LIMIT 1",(sid,task)).fetchone()
    if row:
        try:
            previous=reply_object(row[0])
            if valid(previous):return sid,previous
        except ValueError:
            pass
    session,reply,_=cli(sid,task,prompt,schema=schema)
    try:
        parsed=reply_object(reply)
    except ValueError as err:
        raise Problem(message,502) from err
    require(valid(parsed),message,502)
    return session,parsed


def prepare_direction(sid, key, slot, draw, previous):
    card="ABC"[slot]
    prompt=draw.get("orchestrationInstructions",skill(ORCHESTRATOR)[0])+"\n本阶段只给指定卡片制卡指令，action=prepare_card，card="+card+"。"+dump({
        "brief":draw["brief"],"customer":draw["customer"],"候选类目":draw["categoryPaths"],
        "参考知识":draw.get("knowledge",{}).get(ORCHESTRATOR,[]),"侧重":["用户困惑","课程安排","选课问答"][slot],"已用":previous})
    def valid(value):
        return (value.get("action")=="prepare_card" and value.get("card")==card and
                isinstance(value.get("focus"),str) and value["focus"].strip())
    return direction_reply(sid,"directive:"+key,prompt,ROOT/"server/card-schema.json",valid,"制卡方向回执无效或卡号不符")


def plan_batch_directions(draw):
    prompt = draw["orchestrationInstructions"] + "\n在当前会话一次规划 A、B、C 三份图文的不同表达角度。每个字段只写对应卡片的创作方向。" + dump({
        "客户":draw["customer"], "创作要求":draw["brief"], "选中类目":draw["categorySelection"].get("path"),
        **({"上一批成品":draw["previousAgentCards"]} if draw.get("previousAgentCards") else {}),
        "参考知识":draw.get("knowledge",{}).get(ORCHESTRATOR,[]),
        "角度":{"A":"用户困惑","B":"课程安排","C":"选课问答"}})
    def valid(value):
        return set(value)==set("ABC") and all(isinstance(x,str) and x.strip() for x in value.values())
    _,focuses=direction_reply(draw["sessionId"],"directions:"+draw["id"],prompt,
                              ROOT/"server/batch-directions-schema.json",valid,"三份内容的方向回执不完整")
    draw["directions"] = {k:{"action":"prepare_card","card":k,"focus":focuses[k]} for k in "ABC"}
    with db(True) as c:put(c,"draws",draw)


def submit(p, draw, case_input=None, config_snapshot=..., orchestration_snapshot=None, selection_snapshot=None):
    requested = p.get("requestId","")
    require(isinstance(requested,str) and 0<len(requested)<=150,"需要请求编号")
    signature = hashlib.sha256(json.dumps([draw,p],sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    with gate("request:"+requested, True):
        with db() as c:
            seen = c.execute("SELECT digest,response FROM requests WHERE id=?",(requested,)).fetchone()
            if seen:
                require(seen[0]==signature,"同编号请求参数冲突",409)
                return json.loads(seen[1])
        with gate("session:"+str(p.get("sessionId") or requested), False):
            with db() as c:
                sid = p.get("sessionId") or None
                session = get(c,"sessions",sid) if sid else None
                cid = p.get("customerId") or (session or {}).get("customerId")
                customer = case_input["customer"] if case_input else (get(c,"customers",cid) if cid else None)
                require(not session or not session.get("customerId") or cid==session["customerId"],"该会话已绑定另一客户",409)
                if sid:
                    require(not any(j["sessionId"]==sid and j["status"] in ACTIVE for j in [json.loads(r[0]) for r in c.execute("SELECT data FROM jobs WHERE status IN ('queued','planning','drafting','imaging','finishing')")]),"此会话正在制卡",409)
                brief = str(p.get("brief" if draw else "message","")).strip()[:10000]
                previous_cards = latest_agent_cards(c, session)
                if draw:
                    require(customer,"请先引用客户档案")
                    if case_input and case_input.get("template"):
                        templates = [case_input["template"]]
                    elif case_input and "candidates" in case_input:
                        templates = case_input["candidates"]
                    else:
                        templates = rows(c,"templates")
                    pool = candidates(customer,templates)
                    count=p.get("count",3)
                    require(type(count) is int and count in (1,3),"请选择生成一份或三份")
                    if p.get("templateId"):
                        fixed_evaluation=bool(case_input and case_input.get("renderOnly"))
                        pool=[t for t in pool if t["id"]==p["templateId"]
                              and (fixed_evaluation or category_path(t)==category_path(customer))]
                    require(pool,"没有可用模板，请检查客户类目、指定模板及原笔记来源",422)
                else:
                    require(brief,"请输入消息")
            if draw:
                ids=[uid() for _ in range(count)]
                config=binding(DATA,"content") if config_snapshot is ... else config_snapshot
                render_only=bool(case_input and case_input.get("renderOnly"))
                renderer,renderer_ref=skill(RENDERER)
                if config:
                    renderer=config["instructions"]
                    renderer_ref={"name":RENDERER,"sha256":config["skill_sha256"],"version":config["skill_id"]}
                batch={"id":uid(),"jobIds":ids,"customerId":cid,"customer":customer,"candidates":pool,
                       "categoryPaths":category_paths(pool),"brief":brief,"manual":bool(p.get("templateId")),
                       "renderInstructions":renderer,"skills":[],"created":now()}
                if render_only:
                    require(batch["manual"],"单卡图文生成评测需要固定模板")
                    batch["renderOnly"]=True
                else:
                    orchestration,ref=orchestration_snapshot or skill(ORCHESTRATOR)
                    batch["orchestrationInstructions"]=orchestration
                    batch["skills"].append(ref)
                if not batch["manual"]:
                    selector,ref=selection_snapshot or selection_skill()
                    batch.update(selectionInstructions=selector,selectionSkill=ref)
                    batch["skills"].append(ref)
                batch["skills"].append(renderer_ref)
                frozen=(case_input or {}).get("knowledge")
                batch["knowledge"]=frozen if frozen is not None else content_knowledge.snapshot(DATA,customer,brief)
                if batch["manual"]:
                    batch["knowledge"]={k:v for k,v in batch["knowledge"].items() if k!=SELECTOR}
                if count==3 and not case_input:
                    batch.update(planTogether=True,cardExecution="subagents")
                    if previous_cards:
                        batch["previousAgentCards"] = previous_cards
                if config:batch.update(productionSettings=config,configVersion=config["id"])
                # Start/resume the actual Codex thread locally; generation is a worker task.
                message=brief or ("生成一份图文" if count==1 else "生成三份图文")
                sid=sid or start_production_thread(message)
                reply=""
            else:
                message=brief
                prompt="你是图序工作台的创作助手。请用中文讨论用户的问题。仅依据已确认的客户资料，避免虚构。"+dump({"customer":customer,"message":brief,"上一批成品":previous_cards})
                sid,reply,_=cli(sid,"chat",prompt)
            with db(True) as c:
                session = session or {"id":sid,"title":(brief or customer["name"]+" · "+message)[:36],"created":now()}
                session["customerId"]=cid
                if case_input and case_input.get("evaluationRunId"):
                    session["evaluationRunId"]=case_input["evaluationRunId"]
                    batch["evaluationRunId"]=case_input["evaluationRunId"]
                chat_message(c,sid,"user",message)
                if reply:chat_message(c,sid,"assistant",reply)
                result={"sessionId":sid}
                if draw:
                    did=batch["id"]
                    for i,key in enumerate(ids):
                        j={"id":key,"drawId":did,"sessionId":sid,"customerId":cid,"slot":i,"status":"queued","updated":now()}
                        j["events"]=[{"at":j["updated"],"status":"queued","progress":"已排队"}]
                        c.execute("INSERT INTO jobs VALUES(?,?,?,?,?)",(key,requested+":"+str(i),"queued",dump(j),j["updated"]))
                    put(c,"draws",dict(batch,sessionId=sid))
                    session["latestDrawId"]=did
                    result.update(drawId=did,jobIds=ids)
                put(c,"sessions",session)
                c.execute("INSERT INTO requests VALUES(?,?,?)",(requested,signature,dump(result)))
            if draw:
                record_event(sid,"session","finish","已接续会话" if p.get("sessionId") else "已创建 Codex CLI 会话",run=did)
                for slot,key in enumerate(ids):
                    record_event(sid,"workflow:"+key,"start","ABC"[slot]+" 卡 · 已排队",run=key)
            WAKE.set()
            return result


def validate_plan(t, customer, plan, *, prepare=False):
    require(isinstance(plan,dict) and isinstance(plan.get("note"),dict) and isinstance(plan.get("layers"),list),"备稿缺少笔记或图层结构")
    note = plan["note"]
    if prepare:
        for key in ("title","body"):
            if not isinstance(note.get(key),str):note[key]=""
        tags=note.get("tags")
        note["tags"]=[t if isinstance(t,str) else "" for t in tags] if isinstance(tags,list) and tags else [""]
    require(prepare or all(isinstance(note[k],str) and note[k].strip() for k in ("title","body")) and isinstance(note["tags"],list) and note["tags"] and all(isinstance(tag,str) and tag.strip() for tag in note["tags"]), "备稿缺少笔记字段")
    known=t["renderSpec"]["layers"]
    known_ids={l["id"] for l in known}
    byid={}
    for op in plan["layers"]:
        key=op.get("id") if isinstance(op,dict) else None
        if not isinstance(key,str) or key not in known_ids or key in byid:
            require(prepare,"备稿含未知或重复图层")
            continue
        byid[key]=op
    clean=[]
    for l in known:
        key=l["id"]
        o=byid.get(key,{"action":"keep"})
        action=o.get("action")
        field=l.get("customerField","")
        fact=customer.get("facts",{}).get(field,"") if field else ""
        asset=customer.get("assets",{}).get(key)
        if not l["replaceable"]:o={"action":"keep"}
        elif l.get("required") and l["kind"]=="image" and not asset:o={"action":"needsAsset","reason":field or l["text"]}
        elif field and not fact and l["kind"]=="text":o={"action":"needsInfo","reason":field}
        elif field and fact and l["kind"]=="text":o={"action":"text","text":fact,"reason":field}
        elif action=="replaceImage" and not asset:o={"action":"needsAsset","reason":key}
        elif l.get("required") and action=="remove":o={"action":"needsInfo","reason":field or l["text"]}
        elif prepare and (key not in byid or action not in ("keep","text","recolor","replaceImage","remove","needsInfo","needsAsset")):
            o={"action":"text","text":""} if l["kind"]=="text" else {"action":"keep"}
        else:
            require(key in byid,"备稿遗漏可替换图层 "+key)
        require(o["action"] in ("keep","text","recolor","replaceImage","remove","needsInfo","needsAsset"),"无效的图层操作")
        if o["action"]=="text":
            if prepare and "text" not in o:o["text"]=""
            text=o.get("text","")
            require(l["kind"]=="text" and (prepare or isinstance(text,str) and 0<len(text.replace("\n",""))<=l["maxChars"] and len(text.splitlines())<=l["maxLines"]), "图层 "+key+" 超出字数或行数")
        clean.append({**o,"id":key})
    plan["layers"]=clean
    return plan


def revise_existing_note(j,d):
    """Return a revised note plan, preserving the completed image and its original layer operations."""
    require(j.get("plan"),"没有可复核的既有文稿",422)
    return draft(dict(j),d,[],note_only=True)


def draft(j, d, previous, *, note_only=False):
    template=planning_template(j["template"])
    customer=d["customer"]
    config=d.get("productionSettings")
    use_dash=bool(config and config["provider"]=="bailian")
    options={"model":config["model"]} if config else {}
    required=customer.get("facts",{}).get("必含词",[])
    if isinstance(required,str):required=re.split(r"[\n,，、;；]+",required)
    required=list(dict.fromkeys(w.strip() for w in required if isinstance(w,str) and w.strip()))

    def save_progress():
        if note_only:
            record_event(j["sessionId"],"workflow:"+j["id"],"progress",j.get("progress","正在复核既有文稿"),run=j["id"])
        else:save_job(j,"drafting")

    def ask(task,prompt,data):
        data={**data,"参考知识":d.get("knowledge",{}).get(RENDERER,[])}
        if task!="repair-copy":
            j["progress"]="正在写标题、正文和图层文案" if task=="draft" else "正在逐字段核对客户事实"
            save_progress()
        if use_dash:return qwen(prompt,data,**options)
        thread,answer,_=card_cli(j,task+":"+j["id"],prompt+"仅给 JSON。"+dump(data),final_only=True,**options)
        return reply_object(answer),thread

    existing=j.get("plan") if note_only or j.get("recheckCopy") else None
    if existing and not note_only and (not existing.get("reviewIssues") and existing.get("audit",{}).get("ok") is True):
        j.pop("recheckCopy",None)
        return existing
    checkpoint=None if note_only else j.get("draftCheckpoint")
    if existing and not checkpoint:
        plan=copy.deepcopy(existing)
        previous_issues=plan.pop("reviewIssues",[]) or []
        generated={copy_label(i["field"])+"："+i["reason"] for i in previous_issues if isinstance(i,dict) and "field" in i and "reason" in i}
        plan["warnings"]=[w for w in plan.get("warnings",[]) if isinstance(w,str) and w not in generated]
        plan.pop("audit",None)
        revisions=plan.pop("copyRevisions",[]) or []
        checkpoint={"plan":plan,"receipt":plan.get("receipt"),"revisions":revisions,"baseRound":len(revisions)}
        if note_only:
            ids={op["id"] for op in plan["layers"]}
            checkpoint["imageIssues"]=[i for i in previous_issues if isinstance(i,dict) and i.get("field") in ids]
        else:
            require(not j.get("imageReceipt") and not j.get("result"),"既有成图仅支持笔记复核",409)
            for op in plan["layers"]:
                if "proposedText" in op and op.get("reason","").startswith("图层文案待复核"):
                    op.update(action="text",text=op.pop("proposedText"),reason="复核上一版图层文案")
            j["draftCheckpoint"]=checkpoint
        j["progress"]="复用首稿，重新核对文稿与模板要求"
        save_progress()
    if not checkpoint:
        instruction=(config["instructions"] if config else d.get("renderInstructions",skill(RENDERER)[0]))
        instruction+=('\n本阶段只备稿。输出 {"note":{"title":"…","body":"…","tags":["…"]},"layers":'
                      '[{"id":"L01","action":"text","text":"…","reason":"客户依据"}],"warnings":[]}。'
                      '每层给出 keep/text/recolor/replaceImage/remove/needsInfo/needsAsset 中的一项，锁定层 keep。'
                      '第一版即检查敏感词、模板的 maxChars 和 maxLines、客户事实和完整 requiredWords。'
                      '敏感词即使来自原文或档案也要换一种表达，必含词可分布在标题、正文和标签。必含词与禁词冲突时避开该词，记录待复核。')
        if template.get("pageContext"):
            instruction+=' 本模板有多页。整篇只备一份标题、正文和标签；按 pages 的次序分别规划每一页的全部图层。使用给定唯一 ID，第二页起保留 P2. 等页码前缀。每页按其 imageRule 决定替换，保持跨页文案连续。'
        payload={**template_context(template),"customer":customer,"sensitiveWords":banned_words(customer),
                 "brief":d["brief"],"focus":j["directive"]["focus"],"previous":previous,"requiredWords":required}
        for attempt in range(2):
            try:
                candidate,receipt=ask("draft",instruction,payload)
                plan=validate_plan(template,customer,candidate,prepare=True)
                break
            except (Problem,ValueError,KeyError,TypeError,IndexError,AttributeError) as err:
                if isinstance(err,Problem) and err.status>=500:raise
                if attempt:raise Problem("备稿模型未返回可编辑的笔记与图层结构："+str(err)[:150],422)
                payload["formatCorrection"]="请返回含 note 和 layers 的完整对象。"+str(err)[:160]
                if isinstance(locals().get("candidate"),dict):payload["previousDraft"]=candidate
        checkpoint={"plan":plan,"receipt":receipt,"revisions":[]}
        j["draftCheckpoint"]=checkpoint
        save_progress()

    plan=checkpoint["plan"]
    review=DraftReview(plan,template,customer,required,d["brief"],note_only)
    base_round=checkpoint.get("baseRound",0)
    limit=base_round+4
    revisions=checkpoint["revisions"]
    audit_issues={}
    while True:
        local=review.problems()
        actionable={key:issue for key,issue in local.items() if key in review.fields}
        if not actionable or len(revisions)>=limit:
            try:
                audit_issues=review.audit(ask)
                if list(audit_issues)==["稿件"] and not checkpoint.get("requestedLocation") and len(revisions)<limit:
                    checkpoint["requestedLocation"]=True
                    audit_issues=review.audit(ask,audit_issues["稿件"]["audit"])
            except (ValueError,TypeError,KeyError,IndexError):
                audit_issues={"稿件":{"audit":"事实核对回执格式无效，需人工复核"}}
            review.enable_layer_repair(audit_issues)
            if len(revisions)>base_round and revisions[-1]["pending"]:
                prior=revisions[-1]
                resolved=[k for k in prior["pending"] if k not in local and k not in audit_issues]
                prior["passed"].extend(resolved)
                prior["pending"]=[k for k in prior["pending"] if k not in resolved]
                j["copyRevision"]=prior
            for key,issue in audit_issues.items():
                if key in review.fields:actionable[key]={**actionable.get(key,{}),**issue}
        if not actionable or len(revisions)>=limit:break

        number=len(revisions)+1
        fields=list(actionable)
        j["copyRevision"]=dict(round=number,status="repairing",fields=fields,passed=[],pending=fields)
        j["progress"]="定向修订第 "+str(number)+" 轮 · "+"、".join(copy_label(k)+"（"+copy_reason(v)+"）" for k,v in actionable.items())
        save_progress()
        if existing:
            review.try_local(actionable)
            remaining=review.problems()
            actionable={k:{**remaining.get(k,{}),**audit_issues.get(k,{})} for k in fields if k in remaining or k in audit_issues}
        try:
            if actionable:review.repair(actionable,ask)
        except (ValueError,TypeError,KeyError,IndexError):
            # A malformed patch can be retried while preserving the previous usable draft.
            pass
        remaining=review.problems()
        if number-base_round>=2 or ("body" in fields and "matched" in remaining.get("body",{})):
            review.try_local(remaining)
            review.retain_required_tags()
            remaining=review.problems()
        pending=[k for k in fields if k in remaining or k in audit_issues]
        passed=[k for k in fields if k not in pending]
        revision=dict(round=number,status="checked",fields=fields,passed=passed,pending=pending)
        revisions.append(revision)
        j["copyRevision"]=revision
        j["progress"]="修订第 "+str(number)+" 轮校验 · 已通过 "+("、".join(map(copy_label,passed)) or "0 项")
        if pending:j["progress"]+=" / 待处理 "+"、".join(map(copy_label,pending))
        save_progress()
        audit_issues={}

    unresolved=review.problems()
    for i in checkpoint.get("imageIssues",[]):
        unresolved.setdefault(i["field"],{"audit":i["reason"]})
    for key,issue in audit_issues.items():unresolved[key]={**unresolved.get(key,{}),**issue}
    issues=[{"field":key,"reason":copy_reason(issue)} for key,issue in unresolved.items()]
    # Preserve a usable artwork plan even if a text change cannot fit the template rectangle.
    for op in plan["layers"]:
        issue=unresolved.get(op["id"],{})
        if not note_only and op.get("action")=="text" and ("maxChars" in issue or issue.get("empty")):
            op["proposedText"]=op.pop("text","")
            op["action"]="needsInfo" if review.layers[op["id"]].get("required") else "remove"
            op["reason"]="图层文案待复核："+copy_reason(issue)
    warnings=plan.get("warnings")
    if not isinstance(warnings,list):warnings=[]
    warnings=list(dict.fromkeys([x for x in warnings if isinstance(x,str)]+[copy_label(x["field"])+"："+x["reason"] for x in issues]))
    plan.update(warnings=warnings,reviewIssues=issues,copyRevisions=revisions,
                draftMethod=(config["provider"]+" "+config["model"] if config else "本机 Codex 会话"),
                receipt=checkpoint["receipt"],audit={"ok":not issues,"issues":issues})
    if revisions or issues:
        j["progress"]="终稿需复核 · "+"、".join(copy_label(i["field"]) for i in issues) if issues else "字段修订与事实核对已通过"
        save_progress()
    j.pop("draftCheckpoint",None)
    j.pop("recheckCopy",None)
    return plan


def draw_category(j, d):
    if "selectionInstructions" not in d and not d["manual"]:
        d["selectionInstructions"],d["selectionSkill"]=selection_skill()
        with db(True) as c:put(c,"draws",d)
    if "categorySelection" not in d:
        j["progress"]="读取固定模板类目" if d["manual"] else "正在选类目"
        save_job(j,"planning")
        if d["manual"]:
            category={"provider":"手动指定模板","path":category_path(d["candidates"][0])}
        else:
            # Older queued draws may include catalog paths with no eligible template.
            d["categoryPaths"]=category_paths(d["candidates"])
            require(d["categoryPaths"],"没有可用模板，无法自动选类目",422)
            category=select_category(d["categoryPaths"],d["customer"],d["brief"],d["selectionInstructions"],knowledge=d.get("knowledge",{}).get(SELECTOR,[]))
            category["skill"]=d["selectionSkill"]
        d["categorySelection"]=category
        with db(True) as c:put(c,"draws",d)
    return d["categorySelection"]


def prepare_card_agent(j, d):
    """The parent chooses one category and plans directions before dispatching siblings."""
    if j.get("cardAgent"):
        return True
    with db() as c:
        siblings = [j if key == j["id"] else job(c, key) for key in d["jobIds"]]
    waiting = [s for s in siblings if s is j or (s["status"] == "queued" and not s.get("cardAgent"))]
    error = ""
    try:
        category = draw_category(j, d)
        j["categorySelection"] = category
        if category.get("choice") == "UNSUITABLE":
            for card in waiting:
                card["categorySelection"] = category
                finish_without_template(card)
            return False
        if not d.get("directions"):
            j["progress"] = "主会话正在规划三张卡的方向"
            save_job(j, "planning")
            plan_batch_directions(d)
        j["progress"] = "主会话正在分派子 Agent"
        save_job(j, "planning")
        agents = ensure_card_agents(d, waiting)
    except Exception as exc:
        # A parent turn can stop after spawning only some of its children.
        # Release the verified cards and leave missing ones for explicit retry.
        agents = getattr(exc, "verified_agents", {})
        error = str(exc)[:1000]
    child_ids = {a["threadId"] for a in agents.values()}
    require(len(child_ids) == len(agents) and d["sessionId"] not in child_ids
            and all(a["parentThreadId"] == d["sessionId"] for a in agents.values()),
            "本批子 Agent 与主会话或卡位不符", 502)
    for card in waiting:
        if card["id"] in agents:
            card["cardAgent"] = agents[card["id"]]
            save_job(card, card["status"])
        else:
            card.update(error=error or "未收到本卡子 Agent 的回执", progress=j.get("progress", "主会话分派"))
            save_job(card, "failed")
    return bool(j.get("cardAgent"))


def produce(j, *, select_only=False):
    sid=j["sessionId"]
    with db() as c:
        d=get(c,"draws",j["drawId"])
        earlier=[job(c,k) for k in d["jobIds"][:j["slot"]]]
    previous=[{"template":p.get("templateName"),"title":p.get("plan",{}).get("note",{}).get("title")} for p in earlier]
    if "skills" not in j:
        j["skills"]=d.get("skills") or [skill(ORCHESTRATOR)[1],skill(RENDERER)[1]]
    category=draw_category(j,d)
    j["categorySelection"]=category
    if category.get("choice")=="UNSUITABLE":
        return finish_without_template(j)
    pool=[t for t in d["candidates"] if category_path(t)==category["path"]]
    require(category["path"],"Jev 判断本轮没有合适的内容类目",422)
    require(pool,"所选类目尚无可用模板："+" / ".join(category["path"]),422)
    if "selection" not in j:
        save_job(j,"planning")
        if not d["manual"] and len(pool)>1:
            require(service_key("QINIU_AI_API_KEY"),"自动选模需要 QINIU_AI_API_KEY",503)
        if "directive" not in j:
            j["progress"]="读取两组共用的创作要求" if d.get("renderOnly") else "正在拟定本卡方向"
            save_job(j,"planning")
            if d.get("renderOnly"):
                j["directive"]={"action":"prepare_card","card":"A","focus":d["brief"]}
            elif d.get("planTogether"):
                if not d.get("directions"):
                    plan_batch_directions(d)
                j["directive"]=d["directions"]["ABC"[j["slot"]]]
            else:
                _,j["directive"]=prepare_direction(sid,j["id"],j["slot"],d,previous)
        j["progress"]="读取固定模板" if d["manual"] else "正在选模板"
        save_job(j,"planning")
        if d["manual"]:t,receipt=pool[0],{"provider":"手动指定"}
        else:
            t,receipt=select(pool,d["customer"],j["directive"]["focus"],d["brief"],previous,d["selectionInstructions"],knowledge=d.get("knowledge",{}).get(SELECTOR,[]))
            receipt["skill"]=d["selectionSkill"]
        j["selection"]=receipt
        if receipt.get("choice")=="UNSUITABLE":
            finish_without_template(j)
        else:
            require(t is not None,"Jev 判断该类目中没有合适的模板",422)
            j.update(template=t,templateName=t["name"])
            j["progress"]="已选定模板"
            save_job(j,"planning")
            j.pop("progress",None)
    if select_only:
        if j["status"]!="no_match":
            j["progress"]="已选定模板，等待同一会话备稿"
            save_job(j,"queued")
        return
    if d.get("planTogether") and d.get("directions") and d.get("cardExecution") != "subagents":
        # The session gate is held. Select the remaining cards before rendering
        # the first so the operator sees all three selections in this batch.
        for key in d["jobIds"]:
            with db() as c:other=job(c,key)
            if other["id"]==j["id"] or other["status"]!="queued" or other.get("template"):
                continue
            try:
                produce(other,select_only=True)
            except Exception as exc:
                other["error"]=str(exc)[:1000]
                save_job(other,"failed")
    if j["status"]=="no_match":
        return
    require(j.get("template"),"该次选模未选中模板，请调整要求后重新生产",422)
    generate_card(j,d,previous)


def typeset_cover(j, spec, ops, layers):
    unfit=[]
    image,diff=render(spec,j["imageReceipt"]["image"],ops,layers,unfit=unfit)
    verification,receipt=checks(spec,image,ops)
    return dict(image=image,outsideChangedPixels=diff,checks=verification,ocr=receipt,
                typesetLayers=[key for key in layers if key not in unfit],
                layoutIssues=[{"field":key,"reason":"文字排版超出图层区域，保留制图结果供复核"} for key in unfit])


def finish_sensitive_check(j,customer,spec,ops,persist=None):
    persist=persist or save_job
    result=j["result"]
    words=banned_words(customer)
    def scan(image):
        return check_deliverable(words,j["plan"]["note"],image,spec,j["plan"])
    report=result.get("sensitiveCheck") or scan(result["image"])
    if report["status"]=="命中" and "sensitiveRepair" not in result:
        affected={key for hit in report["hits"] for key in hit.get("layers",[])}
        existing=result.get("typesetLayers",[])
        layers=[key for key in ops if key in affected and key not in existing and ops[key]["action"]=="text"
                and not word_hits(words,[(key,ops[key]["text"])])]
        if layers:
            j["progress"]="成图文字命中禁用词，正在用已校验的排稿重排 "+ "、".join(layers)
            persist(j,"finishing")
            candidate=typeset_cover(j,spec,ops,existing+layers)
            checked=scan(candidate["image"])
            old_words={h["word"] for h in report["hits"]}
            new_words={h["word"] for h in checked["hits"]}
            if checked["status"]=="未命中" or (checked["status"]=="命中" and new_words<=old_words and len(checked["hits"])<len(report["hits"])):
                result.update(candidate)
                report=checked
        result["sensitiveRepair"]={"layers":layers,"status":report["status"]}
        j["progress"]=("成图文字已修订，复查未命中" if report["status"]=="未命中"
                      else "成品已生成，以下位置仍需复核："+ "、".join(dict.fromkeys(h["field"] for h in report["hits"])))
    result["sensitiveCheck"]=report
    persist(j,"finishing")
    j.pop("progress",None)


def render_card_page(j,d,page_number,total,persist):
    sid=j["sessionId"]
    spec=j["template"]["renderSpec"]
    ops={o["id"]:o for o in j["plan"]["layers"]}
    edits=[o for o in ops.values() if o["action"] in ("text","remove","replaceImage","recolor")]
    if "imageReceipt" not in j:
        persist(j,"imaging")
        if edits:
            attachments,manifest=image_inputs(j["template"],j["plan"],d["customer"])
            prompt=(d["productionSettings"]["instructions"] if d.get("productionSettings") else d.get("renderInstructions",skill(RENDERER)[0]))+"\n本阶段调用 ImageGen，第一张附件是基准画布，其余是图层裁片。严格沿用原版坐标和版式。text 操作逐字使用 edits.text，不自行改写或恢复原帖的优惠、日期及课时。将新字完整放入目标层矩形，避免裁字，输出同一比例的本轮 PNG 并报告绝对路径。"+dump({
                "task":j["id"],"page":page_number,"pageCount":total,"template":template_context(j["template"]),"attachments":manifest,"edits":edits,"参考知识":d.get("knowledge",{}).get(RENDERER,[]),
                "note":j["plan"]["note"],"禁用词":banned_words(d["customer"])})
            _,_,receipt=card_cli(j,"image:"+j["id"]+(f":p{page_number}" if page_number>1 else ""),prompt,attachments)
        else:receipt={"threadId":(j.get("cardAgent") or {}).get("threadId",sid),"image":spec["source"],"method":"沿用原图"}
        j["imageReceipt"]=receipt
        persist(j,"finishing")
    if "result" not in j:
        persist(j,"finishing")
        ref,diff=render(spec,j["imageReceipt"]["image"],ops)
        review,ocr_receipt=checks(spec,ref,ops)
        mismatches={r["id"] for r in review if r["match"] is False}
        typeset=[l["id"] for l in spec["layers"] if ops[l["id"]]["action"]=="text"
                 and (l["id"] in mismatches or l["height"]<=24)]
        j["result"]={"typesetLayers":[],"image":ref,"outsideChangedPixels":diff,"checks":review,"ocr":ocr_receipt,"generationThread":j["imageReceipt"]["threadId"],
                     "missing":[o for o in ops.values() if o["action"] in ("needsInfo","needsAsset")]}
        if typeset:
            j["result"].update(typeset_cover(j,spec,ops,typeset))
        persist(j,"finishing")
    finish_sensitive_check(j,d["customer"],spec,ops,persist)


def generate_card(j,d,previous):
    sid=j["sessionId"]
    if "plan" not in j or (j.get("recheckCopy") and not j.get("imageReceipt")):
        if j["status"] != "drafting":
            save_job(j,"drafting")
        j["plan"]=draft(j,d,previous)
        j.pop("recheckCopy",None)
        j.pop("progress",None)
        save_job(j,"imaging")
    ordered=template_pages(j["template"])
    result=j.get("result") or {}
    if len(result.get("pages",[]))!=len(ordered):
        states=j.setdefault("pageRenders",[{} for _ in ordered])
        if j.get("imageReceipt") and not states[0].get("imageReceipt"):
            states[0]["imageReceipt"]=j["imageReceipt"]
        if result and len(ordered)==1 and "image" in result:
            states[0]["result"]=result
        for i,(page,state) in enumerate(zip(ordered,states)):
            if state.get("complete"):continue
            view=dict(state,id=j["id"],sessionId=sid,cardAgent=j.get("cardAgent"),template=image_page(j["template"],page),plan=page_plan(j["plan"],page,i))
            def persist(current,status):
                for k in ("imageReceipt","result"):
                    if k in current:state[k]=current[k]
                if i==0 and "imageReceipt" in state:j["imageReceipt"]=state["imageReceipt"]
                j["pageProgress"]={"page":i+1,"total":len(ordered),"completed":i,
                                   "images":[r["result"]["image"] for r in states[:i]]}
                label="正在生成" if status=="imaging" else "正在核验"
                j["progress"]=(f"第 {i+1}/{len(ordered)} 页 · " if len(ordered)>1 else "")+(current.get("progress") or label)
                save_job(j,status)
            render_card_page(view,dict(d,customer=page_customer(d["customer"],page,i)),i+1,len(ordered),persist)
            state.update(result=view["result"],imageReceipt=view["imageReceipt"],complete=True)
            j["pageProgress"]={"page":i+1,"total":len(ordered),"completed":i+1,
                               "images":[r["result"]["image"] for r in states[:i+1]]}
            save_job(j,"finishing")
        items=[dict(state["result"],page=i+1,sourcePage=p.get("sourcePage",0),source=p["renderSpec"]["source"],
                    imageReceipt=state["imageReceipt"]) for i,(p,state) in enumerate(zip(ordered,states))]
        j["result"]=assembled_result(items)
        j.pop("progress",None)
        j.pop("pageRenders",None)
        save_job(j,"finishing")
    result=j["result"]
    receipt_summary={"image":result["image"],"images":result["images"],"sensitiveCheck":result["sensitiveCheck"]["status"],
                     "pages":[{"page":p["page"],"image":p["image"],"sourcePage":p["sourcePage"],
                               "sensitiveCheck":p["sensitiveCheck"]["status"],"missing":p["missing"],
                               "layoutIssues":p.get("layoutIssues",[])} for p in result["pages"]]}
    card_cli(j,"result:"+j["id"],"记录这份图文校样的完成回执，简短确认。"+dump({"job":j["id"],"template":j["templateName"],"note":j["plan"]["note"],"result":receipt_summary}))
    needs_review=(any(row["match"] is not True for row in j["result"]["checks"]) or
                  bool(j["plan"].get("reviewIssues") or j["result"].get("layoutIssues")))
    save_job(j,"needs_info" if needs_review or j["result"]["missing"] or j["result"]["sensitiveCheck"]["status"] in ("命中","待复核") else "review")


def compose(p):
    source=p["sources"]
    require(set(source)==set(FIELDS),"四项组合来源不完整")
    with db() as c:
        selected={k:job(c,source[k]) for k in FIELDS}
        for j in selected.values():
            require(j["status"] in ("review","needs_info") and j["sessionId"]==p["sessionId"] and j["customerId"]==p["customerId"],"只能组合同一客户及会话已完成的卡片")
        key=hashlib.sha256(dump([p["sessionId"],[source[k] for k in FIELDS]]).encode()).hexdigest()[:28]
        old=c.execute("SELECT data FROM objects WHERE kind='records' AND id=?",(key,)).fetchone()
        if old:return json.loads(old[0])
        customer=get(c,"customers",p["customerId"])
    cover_job=selected["image"]
    cover=cover_job["result"]
    record={k:selected[k]["plan"]["note"][k] for k in FIELDS[:-1]}
    images=cover.get("images") or [cover["image"]]
    ordered=template_pages(cover_job["template"])
    require(len(images)==len(ordered),"成品图片页数与冻结模板不一致",422)
    reports=[]
    for i,(image,page) in enumerate(zip(images,ordered)):
        image_path(image)
        plan=page_plan(cover_job["plan"],page,i) if len(ordered)>1 else cover_job["plan"]
        reports.append(check_deliverable(banned_words(customer),record,image,page["renderSpec"],plan))
    report=checked_pages(reports)
    require(report["status"] not in ("命中","待复核"),"组合稿敏感词检查未通过："+(dump(report["hits"]) if report["hits"] else report["coverOCR"]),422)
    record.update(id=key,kind="card-combination",sessionId=p["sessionId"],customerId=p["customerId"],sources=source,
                  image=cover["image"],images=images,missing=cover["missing"],sensitiveCheck=report,sessionSync="pending",created=now())
    with db(True) as c:
        existing=c.execute("SELECT data FROM objects WHERE kind='records' AND id=?",(key,)).fetchone()
        if existing:return json.loads(existing[0])
        put(c,"records",record)
    WAKE.set()
    return record


def pending_sessions():
    with db() as c:
        return [sid for sid, in c.execute("""
            SELECT json_extract(data,'$.sessionId') AS sid FROM (
                SELECT data,updated FROM jobs WHERE status='queued'
                UNION ALL
                SELECT data,updated FROM objects WHERE kind='records' AND json_extract(data,'$.sessionSync')='pending'
            ) GROUP BY sid ORDER BY MIN(updated),sid
        """)]


def has_compose_receipt(c, record):
    return c.execute("SELECT 1 FROM cli_turns WHERE session=? AND task=? LIMIT 1",
                     (record["sessionId"], "compose:"+record["id"])).fetchone() is not None


def run_session_head(sid, release_parent):
    # The caller holds the same session gate as chat and submission. Read the
    # queue again under that gate: another worker may have finished or retried.
    with db(True) as c:
        card = c.execute("""SELECT data,updated FROM jobs WHERE status='queued'
            AND json_extract(data,'$.sessionId')=? ORDER BY rowid LIMIT 1""", (sid,)).fetchone()
        sync = c.execute("""SELECT data,updated FROM objects WHERE kind='records'
            AND json_extract(data,'$.sessionSync')='pending' AND json_extract(data,'$.sessionId')=?
            ORDER BY updated,rowid LIMIT 1""", (sid,)).fetchone()
        if not card and not sync:
            return False
        record = None
        if sync and (not card or sync[1] < card[1]):
            record = json.loads(sync[0])
            if has_compose_receipt(c, record):
                record["sessionSync"] = "done"
                put(c, "records", record)
                return True
            record["sessionSync"] = "syncing"
            put(c, "records", record)
    if record:
        try:
            cli(sid, "compose:"+record["id"], "记录最终组合稿及其四项来源，简短确认。"+dump(record))
            record["sessionSync"] = "done"
        except Exception as err:
            record.update(sessionSync="failed", syncError=str(err))
        with db(True) as c:
            put(c, "records", record)
    else:
        j = json.loads(card[0])
        # Commit a running stage before any provider call. A crashed process may
        # already have incurred charges even when no provider receipt survived.
        stage = "planning"
        if "imageReceipt" in j:
            stage = "finishing"
        elif "plan" in j:
            stage = "imaging"
        elif "template" in j:
            stage = "drafting"
        save_job(j, stage)
        try:
            with db() as c:
                draw = get(c, "draws", j["drawId"])
            if draw.get("cardExecution") == "subagents":
                if not prepare_card_agent(j, draw):
                    return True
                # The claim is committed, and this worker is the sole writer of its
                # child. The other workers can now claim B/C under the parent gate.
                release_parent()
                WAKE.set()
            produce(j)
        except Exception as err:
            j["error"] = str(err)[:1000]
            save_job(j, "failed")
    return True


def consume_one():
    for sid in pending_sessions():
        with ExitStack() as stack:
            try:
                stack.enter_context(gate("session:"+sid, False))
            except Problem as err:
                if err.status == 409:
                    continue
                raise
            if run_session_head(sid,stack.close):
                return True
    return False


def consume():
    while True:
        try:
            if consume_one():
                WAKE.set()
                continue
        except Exception:
            logging.getLogger(__name__).exception("生产队列调度失败")
        WAKE.wait(1)
        WAKE.clear()


def worker_limit():
    try:
        limit = int(os.environ.get("TUXU_PRODUCTION_WORKERS", 3))
        if 1 <= limit <= 16:
            return limit
    except ValueError:
        pass
    logging.getLogger(__name__).warning("TUXU_PRODUCTION_WORKERS 须为 1 到 16，已采用默认值 3")
    return 3


_workers = []


def recover():
    # serve.py already owns this data directory's exclusive cross-process lock.
    # Protect repeated startup calls within the owning process as well.
    with CONTROL:
        if _workers:
            return
        discard_abandoned_inputs()
        with db() as c:
            declined=c.execute("""SELECT data FROM jobs WHERE status='failed'
                AND json_extract(data,'$.template') IS NULL
                AND (json_extract(data,'$.selection.choice')='UNSUITABLE'
                     OR json_extract(data,'$.categorySelection.choice')='UNSUITABLE')
                AND json_extract(data,'$.error') IN ('Jev 判断本轮没有合适的内容类目','Jev 判断该类目中没有合适的模板',
                     '该次选模未选中模板，请调整要求后重新生产')""").fetchall()
            unfinished = c.execute("""SELECT data FROM jobs WHERE status NOT IN
                ('queued','review','needs_info','no_match','failed','interrupted')""").fetchall()
        for data, in declined:
            finish_without_template(json.loads(data))
        for data, in unfinished:
            j = json.loads(data)
            j["progress"] = "服务重启，制卡已中断"
            save_job(j, "interrupted")
        with db(True) as c:
            syncing = c.execute("""SELECT data FROM objects WHERE kind='records'
                AND json_extract(data,'$.sessionSync')='syncing'""").fetchall()
            for data, in syncing:
                record = json.loads(data)
                if has_compose_receipt(c, record):
                    record["sessionSync"] = "done"
                else:
                    record.update(sessionSync="failed", syncError="服务重启，未取得完成回执，可重试回写")
                put(c, "records", record)
        for i in range(worker_limit()):
            worker = threading.Thread(target=consume, daemon=True, name=f"production-worker-{i+1}")
            worker.start()
            _workers.append(worker)
