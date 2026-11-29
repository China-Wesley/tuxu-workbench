"""Bind each production card to a real, independently resumable child of its Codex thread."""
import fcntl
import json
from itertools import count
from pathlib import Path
from uuid import UUID

from codex_session import agent
from providers import cli
from store import DATA, Problem, db, dump, get, now, put, require


KIND = "card_agents"


def check_target(parent,child,task):
    """Check the persisted, verified binding before a CLI turn or an image receipt goes to a card."""
    parts=task.split(":")
    require(len(parts)>=2 and child and child!=parent,"子 Agent 任务未绑定到素材卡",409)
    with db() as c:
        row=c.execute("SELECT data FROM objects WHERE kind=? AND id=?",(KIND,parts[1])).fetchone()
    link=json.loads(row[0]) if row else {}
    require(link.get("parentThreadId")==parent and link.get("threadId")==child,"子 Agent 与主会话或素材卡不符",409)
    return link


def _lineage(thread,parent):
    origin=(thread.get("source") or {})
    spawn=(origin.get("subAgent") or {}) if isinstance(origin,dict) else {}
    spawn=spawn.get("thread_spawn") if isinstance(spawn,dict) else None
    if (not isinstance(spawn,dict) or thread.get("parentThreadId")!=parent
            or spawn.get("parent_thread_id")!=parent or spawn.get("depth")!=1
            or Path(thread.get("cwd") or "/").resolve()!=(DATA/"cli-workspace").resolve()):
        return None
    return spawn.get("agent_path")


def _discover(parent,draw_id,wanted):
    """Use native lineage and canonical task path; no model-provided thread ID is authoritative."""
    by_path={"/root/"+name:key for key,name in wanted.items()}
    links={}
    with agent(experimental=True) as (rpc,_,__):
        seq=count(2)
        parent_info=rpc(next(seq),"thread/read",{"threadId":parent,"includeTurns":False})["thread"]
        require(parent_info.get("id")==parent and not parent_info.get("parentThreadId") and
                Path(parent_info.get("cwd") or "/").resolve()==(DATA/"cli-workspace").resolve(),
                "主会话与本机工作台不符",409)
        cursor=None
        while True:
            args=dict(parentThreadId=parent,sourceKinds=["subAgentThreadSpawn"],limit=100)
            if cursor:args["cursor"]=cursor
            page=rpc(next(seq),"thread/list",args)
            for entry in page["data"]:
                path=_lineage(entry,parent)
                if path not in by_path:continue
                key=by_path[path]
                child=str(UUID(entry["id"]))
                require(child!=parent and key not in links,"检测到同一卡位对应多个原生子 Agent，请核对会话",409)
                detail=rpc(next(seq),"thread/read",{"threadId":child,"includeTurns":False})["thread"]
                require(detail.get("id")==child and _lineage(detail,parent)==path,"无法核验原生子 Agent 的归属",409)
                links[key]=dict(id=key,jobId=key,drawId=draw_id,threadId=child,parentThreadId=parent,
                                taskName=wanted[key],agentPath=path,createdAt=now())
            cursor=page.get("nextCursor")
            if not cursor:break
    if links:
        with db(True) as c:
            for link in links.values():put(c,KIND,link)
    return links


def ensure_card_agents(draw,jobs):
    """Create missing card agents in one parent turn. A retry first recovers any native children."""
    parent=str(UUID(draw["sessionId"]))
    draw_id=draw["id"]
    requested={}
    for job in jobs:
        key=job["id"]
        slot=job["slot"]
        require(type(slot) is int and 0<=slot<3 and job["sessionId"]==parent and job["drawId"]==draw_id
                and draw["jobIds"][slot:slot+1]==[key] and key not in requested,"卡位与主会话批次不符",409)
        requested[key]=f"card_{'abc'[slot]}_{UUID(key).hex}"
    if not requested:return {}

    # The native spawn and SQLite write cannot share a transaction. A per-parent
    # file lock protects concurrent service instances; native discovery closes the crash window.
    locks=DATA/"card-agents"
    locks.mkdir(exist_ok=True)
    with (locks/(parent+".lock")).open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        links={}
        with db() as c:
            session=get(c,"sessions",parent)
            stored_draw=get(c,"draws",draw_id)
            require(stored_draw.get("sessionId")==parent and stored_draw["jobIds"]==draw["jobIds"]
                    and not session.get("evaluationRunId"),"原生三卡分派仅用于当前创作会话",409)
            for key in requested:
                row=c.execute("SELECT data FROM objects WHERE kind=? AND id=?",(KIND,key)).fetchone()
                if row:
                    link=json.loads(row[0])
                    require(link["parentThreadId"]==parent and link["drawId"]==draw_id and link["taskName"]==requested[key],
                            "已有卡片的子 Agent 归属不符",409)
                    links[key]=link
        missing={key:name for key,name in requested.items() if key not in links}
        def discover_missing():
            try:links.update(_discover(parent,draw_id,missing))
            except (Problem,OSError,TypeError,KeyError,ValueError) as cause:
                error=Problem("暂时无法核验缺少的原生子 Agent，已绑定的卡位可继续",getattr(cause,"status",503))
                error.verified_agents=dict(links)
                raise error from cause
        if missing:
            discover_missing()
        missing={key:name for key,name in missing.items() if key not in links}
        if missing:
            settings=stored_draw.get("productionSettings") or {}
            model=settings.get("model") if settings.get("provider")=="codex" else None
            model_rule="spawn_agent 的 model 参数逐字使用 "+dump(model)+"。" if model and model!="default" else ""
            instructions=("这是图序制卡分派回合。立即逐一调用 collaboration.spawn_agent 创建列出的子 Agent。"
                          "每个 task_name 必须逐字照用，fork_turns=none。"+model_rule+"message 使用“你是本卡的制作助手，此轮仅回复已就绪并结束，"
                          "后续工作台将续接你完成制卡”。仅创建清单里的 Agent；不改名、不重复创建、不委托其他工具、"
                          "不生成图文。收到所有 spawn 回执后直接结束主回合。清单："+dump(list(missing.values())))
            failure=None
            try:
                cli(parent,"card-agents:"+draw_id,instructions,spawn_agents=True)
            except (Problem,OSError) as error:
                failure=error
            # Even a lost final reply can have created some or all of the real children.
            discover_missing()
            if any(key not in links for key in missing):
                vacant=["ABC"[draw["jobIds"].index(key)] for key in missing if key not in links]
                error=Problem("父会话未返回可核验的 "+"、".join(vacant)+" 卡子 Agent，重试会复用已创建的卡位"+
                              ("："+str(failure) if failure else ""),getattr(failure,"status",502))
                error.verified_agents=links
                raise error from failure
        return links


def ensure_card_agent(job):
    with db() as c:draw=get(c,"draws",job["drawId"])
    return ensure_card_agents(draw,[job])[job["id"]]
