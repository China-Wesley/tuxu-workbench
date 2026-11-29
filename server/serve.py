import argparse
import fcntl
import hashlib
import json
import mimetypes
import os
import re
import shutil
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from PIL import Image
import cli_telemetry
import evaluation_host
import native_evaluation
from catalog import dispatch as catalog_route
from key_store import storage_status
from layers import analyze
from template_pages import edited_page, save_pages
from providers import cli, connect_service, service_key, qwen
from production import content_knowledge, skill
from stage_settings import TEMPLATE_SKILL, binding
from store import DATA, ROOT, Problem, db, dump, get, image_path, ingest, init, now, put, require, rows, uid
from workflow import ACTIVE, WAKE, category_path, compose, job, recover, submit

KINDS=("materials","templates","customers","sessions","draws","records")
WEB=ROOT/"web"


def note_fields(p):
    title=str(p.get("title","")).strip()
    require(title and isinstance(p.get("tags",[]),list),"请填写标题并提供标签列表")
    return {"title":title,"body":str(p.get("body","")).strip(),"tags":[str(t).lstrip("#") for t in p.get("tags",[]) if str(t).strip()]}


def categories(p):
    values={k:str(p.get(k,"")).strip() for k in ("category","sub")}
    require(all(values.values()),"请选择或填写两级类目")
    return values


def material(p):
    require(isinstance(p.get("images"),list) and 1<=len(p["images"])<=30,"请选择 1–30 张原图")
    item={**note_fields(p),**categories(p),"id":uid(),"noteId":str(p.get("noteId","")),"sourceUrl":str(p.get("sourceUrl","")),
          "images":[ingest(i) for i in p["images"]],"created":now()}
    with db(True) as c:return put(c,"materials",item)


def analyze_material(p, snapshot=None, config_snapshot=...):
    with db() as c:m=snapshot or get(c,"materials",p["materialId"])
    page=p.get("page",0)
    engine=p.get("engine","codex")
    require(engine in ("local","bailian","vision","manual","codex"),"不支持的识别方式")
    if engine=="codex":
        config=binding(DATA,"template") if config_snapshot is ... else config_snapshot
        spec=analyze(m,page,engine,p.get("boxes"),config=config)
    else:
        spec=analyze(m,page,engine,p.get("boxes"))
    key=hashlib.sha256(dump([m["id"],page,spec]).encode()).hexdigest()
    with db(True) as c:put(c,"analyses",{"id":key,"materialId":m["id"],"page":page,"spec":spec})
    return {"analysisId":key,"renderSpec":spec}


def save(p, evaluation_material=None):
    item=p["item"]
    kind=p["kind"]
    with db(True) as c:
        prev=get(c,kind,item["id"]) if item.get("id") else None
        if prev:require(prev["detailRevision"]==p.get("expectedRevision"),"其他窗口已更新，请刷新后重试",409)
        rev=(prev or {}).get("detailRevision",0)+1
        base={"id":(prev or {}).get("id") or uid(),"detailRevision":rev,**categories(item),"name":str(item.get("name","")).strip()}
        require(base["name"],"请填写名称")
        if kind=="customers":
            require(str(item.get("product","")).strip() and isinstance(item.get("facts",{}),dict),"请填写产品和客户资料")
            assets={k:ingest(v) for k,v in item.get("assets",{}).items() if v}
            return put(c,kind,{**base,"product":item["product"],"facts":item.get("facts",{}),"assets":assets,
                               **{k:str(item.get(k,"")).strip() for k in ("source","sourceTitle","sourceNoteId")}})
        require(kind=="templates","未知记录种类")
        template={**base,**save_pages(c,item,prev,evaluation_material)}
        return template if evaluation_material else put(c,kind,template)


def receipt_summary(receipt):
    return {k:v for k,v in receipt.items() if k!="input"}


def state():
    with db() as c:
        result={k:rows(c,k) for k in KINDS}
        blind_runs={row[0] for row in c.execute("""SELECT id FROM objects WHERE kind='production_eval_runs'
                     AND json_extract(data,'$.mode')='paired' AND json_extract(data,'$.choice') IS NULL""")}
        hidden={session["id"] for session in result["sessions"] if session.get("evaluationRunId") in blind_runs}
        result["sessions"]=[s for s in result["sessions"] if s["id"] not in hidden]
        for collection in ("draws","records"):
            result[collection]=[x for x in result[collection] if x.get("sessionId") not in hidden]
        for draw in result["draws"]:
            if "knowledge" in draw:
                draw["knowledgeRefs"]=content_knowledge.references(draw.pop("knowledge"))
            for key in ("candidates","customer","productionSettings","renderInstructions","orchestrationInstructions","selectionInstructions","previousAgentCards"):
                draw.pop(key,None)
            if "categorySelection" in draw:
                draw["categorySelection"]=receipt_summary(draw["categorySelection"])
            if "categoryHistory" in draw:
                draw["categoryHistory"]=[receipt_summary(r) for r in draw["categoryHistory"]]
        result["messages"]=[m for m in reversed(rows(c,"chat_messages")) if m["sessionId"] not in hidden]
        result["jobs"]=[]
        for (v,) in c.execute("SELECT data FROM jobs ORDER BY rowid"):
            j=json.loads(v)
            if j["sessionId"] in hidden:continue
            if "categorySelection" in j:j["categorySelection"]=receipt_summary(j["categorySelection"])
            if "selectionHistory" in j:j["selectionHistory"]=[receipt_summary(r) for r in j["selectionHistory"]]
            template=j.get("template",{})
            spec=template.get("renderSpec",{})
            note=spec.get("note",{})
            checkpoint=j.get("draftCheckpoint") or {}
            draft_note=(checkpoint.get("plan") or {}).get("note")
            result["jobs"].append({k:v for k,v in j.items() if k not in ("template","selection","draftCheckpoint","pageRenders")} |
                                   {"source":spec.get("source"), "templateId":template.get("id"), "draftNote":draft_note,
                                    "sourceNoteTitle":note.get("title",""), "sourceNoteExcerpt":note.get("body","")[:100],
                                    "selection":receipt_summary(j.get("selection",{}))})
        return result


def template_rules(p, config_snapshot=...):
    config=binding(DATA,"template") if config_snapshot is ... else config_snapshot
    if config:
        prompt=config["instructions"]
        receipt=({"name":TEMPLATE_SKILL,"version":config["skill_id"],"sha256":config["skill_sha256"]}
                 if config.get("skill_id") else None)
    else:
        prompt,receipt=skill(TEMPLATE_SKILL)
    if config and config["provider"]=="codex":
        req,reply,_=cli(None,"template-rules",prompt+" 仅输出包含 cover 和 note 的 JSON。"+dump(p),model=config["model"])
        res=json.loads(reply.strip().removeprefix("```json").removesuffix("```").strip())
    else:
        res,req=qwen(prompt,p,model=config["model"]) if config else qwen(prompt,p)
    require(all(isinstance(res.get(k),str) and res[k].strip() for k in ("cover","note")),"规则草稿无效",502)
    return {**res,"requestId":req,"configVersion":config["id"] if config else None,"ruleSkill":receipt}


def route(path,p):
    if path=="/api/production/draws":return submit(p,True)
    if path=="/api/template/quality":
        with db() as c:analysis=get(c,"analyses",p.get("analysisId"))
        return edited_page(analysis,p,"","",{})["renderSpec"]["layerQuality"]
    if path=="/api/template/analyze":
        require(p.get("engine","codex") in ("local","codex"),"请选择本机 OCR 或 Codex 视觉识别")
        return analyze_material(p)
    if path=="/api/template/save":
        require(p.get("kind")=="templates","仅支持保存模板")
        return save(p)
    if path.startswith("/api/catalog/"):return catalog_route(path,p)
    if path=="/api/engines/storage":return storage_status()
    if path in ("/api/engines/connect","/api/engines/store"):
        return connect_service(p.get("provider"),p.get("key"))
    if path=="/api/template-rules":return template_rules(p)
    prefix="/api/workspace/"
    require(path.startswith(prefix),"接口不存在",404)
    op=path[len(prefix):]
    if op in ("materials","capture"):return material(p)
    if op=="analyze-material":return analyze_material(p)
    if op=="save":return save(p)
    if op in ("messages","draws"):return submit(p,op=="draws")
    if op=="compose":return compose(p)
    with db(True) as c:
        if op=="cards":
            require(1<=len(p["jobIds"])<=3,"请选择 1–3 张卡")
            cards=[job(c,k) for k in p["jobIds"]]
            require(all(j["customerId"]==p["customerId"] and j["sessionId"]==p["sessionId"] for j in cards),"卡片归属不一致")
            return cards
        if re.fullmatch("jobs/[^/]+/retry",op):
            j=job(c,op.split("/")[1])
            require(j["status"] in ("interrupted","failed"),"仅失败或中断任务可以重试",409)
            draw=get(c,"draws",j["drawId"])
            category=draw.get("categorySelection",{})
            template_id=p.get("templateId")
            if template_id:
                require(not j.get("template") and j.get("directive"),"此卡无法更换模板",409)
                template=next((t for t in draw["candidates"] if t["id"]==template_id and category_path(t)==category.get("path")),None)
                require(template,"请选择本轮已选类目中的候选模板",422)
            if not j.get("template") and j.get("selection"):
                j.setdefault("selectionHistory",[]).append(j.pop("selection"))
            if category and not category.get("path"):
                draw.setdefault("categoryHistory",[]).append(draw.pop("categorySelection"))
                put(c,"draws",draw)
                j.pop("categorySelection",None)
            if template_id:
                j.update(template=template,templateName=template["name"],selection={"provider":"手动指定","choice":template_id})
            if j.get("plan",{}).get("reviewIssues") and not j.get("imageReceipt"):
                j["recheckCopy"]=True
            j.pop("progress",None)
            j.update(status="queued",updated=now())
            j.pop("error",None)
            j.setdefault("events",[]).append({"at":j["updated"],"status":"queued","progress":"重新排队"})
            c.execute("UPDATE jobs SET status='queued',data=?,updated=? WHERE id=?",(dump(j),j["updated"],j["id"]))
        elif re.fullmatch("records/[^/]+/retry",op):
            r=get(c,"records",op.split("/")[1])
            require(r.get("sessionSync")=="failed","该回写没有失败",409)
            r["sessionSync"]="pending"
            return put(c,"records",r)
        else:
            raise Problem("接口不存在",404)
    cli_telemetry.record_event(j["sessionId"],"workflow:"+j["id"],"start","ABC"[j["slot"]]+" 卡 · 重新排队",run=j["id"])
    WAKE.set()
    return j


def production_evaluation(path, payload):
    return native_evaluation.dispatch(path.removeprefix("/api/evaluation/production/"),payload,
                                      analyze_material,template_rules,save,route)


class Handler(BaseHTTPRequestHandler):
    def reply(self, status, body, mime):
        self.send_response(status)
        self.send_header("Content-Type",mime)
        self.send_header("Content-Length",str(len(body)))
        self.send_header("Cache-Control","no-store" if not self.path.startswith("/api/media/") else "private,max-age=31536000,immutable")
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("X-Frame-Options","SAMEORIGIN")
        self.send_header("Referrer-Policy","no-referrer")
        self.end_headers()
        self.wfile.write(body)

    def serve(self,post):
        try:
            origin="http://"+self.headers.get("Host","")
            host=urlsplit(origin).hostname
            require(host in ("127.0.0.1","localhost"),"仅接受本机访问",403)
            path=urlsplit(self.path).path
            if post:
                require(self.headers.get("Origin",origin)==origin and self.headers.get_content_type()=="application/json","需要同源 JSON 请求",403)
                if path in ("/api/engines/connect","/api/engines/store"):
                    require(self.headers.get("Origin")==origin,"请在本机配置页提交密钥",403)
                    require(int(self.headers.get("Content-Length",0))<=4096,"配置请求过大",413)
                n=int(self.headers.get("Content-Length",0))
                if path.startswith("/api/evaluation/"):require(n<=2_000_000,"评测请求过大",413)
                require(0<n<=100*1024**2,"请求体大小无效",413)
                payload=json.loads(self.rfile.read(n))
                require(isinstance(payload,dict),"请输入 JSON 对象")
                if path=="/api/studio/chat":
                    from studio_chat import stream_http
                    return stream_http(self,payload)
                if path.startswith("/api/evaluation/production/"):
                    result=production_evaluation(path,payload)
                elif path.startswith("/api/evaluation/"):
                    return evaluation_host.forward(self,self.path[len("/api/evaluation/"):],payload)
                else:result=route(path,payload)
            elif path=="/evaluation-module.js":return self.reply(200,evaluation_host.MODULE.read_bytes(),"text/javascript; charset=utf-8")
            elif path.startswith("/api/evaluation/production/"):result=production_evaluation(path,None)
            elif path.startswith("/api/evaluation/"):return evaluation_host.forward(self,self.path[len("/api/evaluation/"):])
            elif path=="/api/workspace/config-capabilities":result={"stageVersions":True}
            elif path=="/api/engines":
                result={"bailian":bool(service_key("DASHSCOPE_API_KEY")),"jev":bool(service_key("QINIU_AI_API_KEY")),
                        "codex":bool(shutil.which(os.getenv("TUXU_CODEX_BIN","codex"))),"vision":bool(shutil.which("swiftc"))}
            elif path=="/api/workspace/state":result=state()
            elif re.fullmatch(r"/api/workspace/draws/[^/]+/selections",path):
                with db() as c:
                    draw=get(c,"draws",path.split("/")[4])
                    fields=("id","slot","status","templateName","selection","selectionHistory","error")
                    result={"category":draw.get("categorySelection"),"categoryHistory":draw.get("categoryHistory",[]),
                            "jobs":[{k:v for k,v in job(c,key).items() if k in fields} for key in draw["jobIds"]]}
            elif re.fullmatch(r"/api/workspace/draws/[^/]+/templates/[^/]+",path):
                with db() as c:draw=get(c,"draws",path.split("/")[4])
                result=next((t for t in draw["candidates"] if t["id"]==path.split("/")[6]),None)
                require(result,"本轮候选模板不存在",404)
            elif path.startswith("/api/media/"):
                f=image_path(path)
                return self.reply(200,f.read_bytes(),mimetypes.guess_type(f)[0])
            elif re.fullmatch(r"/api/workspace/(jobs|records)/[^/]+",path):
                _,_,_,kind,key=path.split("/")
                with db() as c:result=job(c,key) if kind=="jobs" else get(c,kind,key)
            elif re.fullmatch(r"/api/workspace/sessions/[^/]+/turns",path):
                sid=path.split("/")[4]
                with db() as c:
                    cli_telemetry.visible_session(c,sid)
                    result=[dict(seq=seq,task=task,reply=cli_telemetry.public_text(reply),created=at)
                            for seq,task,reply,at in c.execute("SELECT seq,task,reply,created FROM cli_turns WHERE session=? ORDER BY seq",(sid,))]
            elif re.fullmatch(r"/api/workspace/sessions/[^/]+/events",path):
                result=cli_telemetry.page(path.split("/")[4],parse_qs(urlsplit(self.path).query))
            elif path in ("/","/index.html","/app.js","/style.css"):
                f=WEB/("index.html" if path=="/" else path[1:])
                return self.reply(200,f.read_bytes(),mimetypes.guess_type(f)[0]+"; charset=utf-8")
            else:raise Problem("页面不存在",404)
            self.reply(200,dump(result).encode(),"application/json; charset=utf-8")
        except (BrokenPipeError,ConnectionResetError):pass
        except Exception as err:
            status=err.status if isinstance(err,Problem) else (400 if isinstance(err,(ValueError,KeyError,TypeError)) else 500)
            self.reply(status,dump({"error":str(err)[:800]}).encode(),"application/json; charset=utf-8")

    def do_GET(self):self.serve(False)
    def do_POST(self):self.serve(True)


if __name__=="__main__":
    args=argparse.ArgumentParser()
    args.add_argument("--port",type=int,default=8743)
    port=args.parse_args().port
    os.umask(0o077)
    init()
    lock=(DATA/"worker.lock").open("a")
    try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    except BlockingIOError:raise SystemExit("本资料库已有服务运行")
    http=ThreadingHTTPServer(("127.0.0.1",port),Handler)
    cli_telemetry.close_open_runs()
    recover()
    native_evaluation.resume(analyze_material,template_rules,save)
    print(f"图序工作台 http://127.0.0.1:{http.server_port}  数据 {DATA}",flush=True)
    http.serve_forever()
