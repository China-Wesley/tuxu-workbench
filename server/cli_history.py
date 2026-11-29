"""Read public turn events from pre-telemetry workbench sessions."""
import json
import os
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path

from codex_session import visible_agent_message
from store import DATA


def timestamp(value):
    if not isinstance(value,str):
        return None
    try:
        dt=datetime.fromisoformat(value.replace("Z","+00:00"))
        if not dt.tzinfo:
            return None
        return dt.astimezone(timezone.utc).isoformat(timespec="milliseconds")
    except ValueError:
        return None


def rollout_rows(sid):
    home=Path(os.environ.get("CODEX_HOME",Path.home()/".codex"))
    for base in (home/"sessions",home/"archived_sessions"):
        for path in base.glob("**/rollout-*-"+sid+".jsonl"):
            if not path.resolve().is_relative_to(base.resolve()):
                continue
            try:
                with path.open("rb") as stream:
                    meta=json.loads(stream.readline(65536))
                    payload=meta.get("payload") or {}
                    if (meta.get("type")!="session_meta" or payload.get("id")!=sid
                        or payload.get("cwd")!=str(DATA/"cli-workspace")):
                        continue
                    while True:
                        # Attached reference images and tool returns may occupy large single lines.
                        line=stream.readline(1024*1024)
                        if not line:
                            return
                        if not line.endswith(b"\n") and len(line)==1024*1024:
                            while line and not line.endswith(b"\n"):
                                line=stream.readline(1024*1024)
                            continue
                        try:
                            row=json.loads(line)
                            if isinstance(row,dict):
                                yield row
                        except (ValueError,UnicodeError):
                            continue
            except (OSError,ValueError,AttributeError,UnicodeError):
                continue


def history_key(sid,source):
    return "history-"+uuid.uuid5(uuid.UUID(sid),source).hex


def public_tool(name):
    if isinstance(name,str) and name.rsplit(".",1)[-1] in {
        "imagegen","image_gen","image_gen__imagegen","image_generation","generate_image"
    }:
        return "ImageGen 制图"
    if isinstance(name,str) and re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]{0,79}",name):
        return "工具 "+name+" · "
    return "工具调用"


def read_turns(sid,cutoff):
    turns=[]
    turn=None
    for row in rollout_rows(sid):
        at=timestamp(row.get("timestamp"))
        item=row.get("payload")
        if at is None or at>=cutoff or not isinstance(item,dict):
            continue
        typ,sub=row.get("type"),item.get("type")
        if typ=="event_msg" and sub=="task_started":
            run=history_key(sid,"turn:"+str(item.get("turn_id") or at))
            turn={"run":run,"events":[],"tools":{},"has_assistant":False,
                  "blocked_ids":set(),"blocked_text":set(),"restricted":False,"opaque":False}
            turns.append(turn)
        if turn is None:
            continue
        events=turn["events"]
        entry=dict(at=at,itemId="",run=turn["run"])
        if typ=="event_msg":
            if sub=="task_started":
                events.append(dict(entry,kind="start",text="Codex 开始执行"))
            elif sub in ("task_complete","turn_aborted"):
                ok=sub=="task_complete"
                turn.update(end=at,completed=ok)
                events.append(dict(entry,kind="finish" if ok else "error",text="Codex 执行完成" if ok else "Codex 执行中断"))
                turn=None
            elif sub=="agent_message":
                add_message(turn,entry,"legacy",item,item.get("message"))
        elif typ=="response_item":
            if sub=="message" and item.get("role")=="assistant":
                parts=[part["text"] for part in (item.get("content") or []) if isinstance(part,dict)
                       and part.get("type")=="output_text" and isinstance(part.get("text"),str)]
                add_message(turn,entry,"assistant",item,"\n".join(parts))
            elif sub in ("function_call","custom_tool_call","image_generation_call"):
                label="ImageGen 制图" if sub=="image_generation_call" else public_tool(item.get("name"))
                if sub=="image_generation_call":
                    events.append(dict(entry,kind="tool",text=label+"已执行"))
                else:
                    turn["tools"][item.get("call_id")]=label
                    events.append(dict(entry,kind="tool",text=label+"已开始"))
            elif sub in ("function_call_output","custom_tool_call_output"):
                label=turn["tools"].pop(item.get("call_id"),None)
                if label:
                    events.append(dict(entry,kind="tool",text=label+"已返回"))
    for t in turns:
        filtered=[]
        for e in t["events"]:
            if e["kind"] in ("legacy","assistant"):
                if e["kind"]=="legacy" and (t["has_assistant"] or t["restricted"]):
                    continue
                if t["opaque"] or e["itemId"] in t["blocked_ids"] or e["text"] in t["blocked_text"]:
                    continue
                e["kind"]="assistant"
            filtered.append(e)
        t["events"]=filtered
    return turns


def add_message(turn,entry,kind,item,text):
    item_id=item.get("id") or item.get("item_id")
    item_id=item_id if isinstance(item_id,str) else ""
    moderation=item.get("moderation") or {}
    valid_moderation=isinstance(moderation,dict) and isinstance(moderation.get("display") or {},dict)
    visible=(valid_moderation and visible_agent_message(item) and item.get("channel") in (None,"commentary","final","final_answer")
             and item.get("recipient") in (None,"all"))
    if not visible:
        if item_id:
            turn["blocked_ids"].add(item_id)
        if isinstance(text,str) and text:
            turn["blocked_text"].add(text)
        if item.get("moderation"):
            turn["restricted"]=True
            if not item_id and not text:
                turn["opaque"]=True
        return
    if isinstance(text,str) and text:
        turn["events"].append(dict(entry,kind=kind,itemId=item_id,text=text))
        if kind=="assistant":
            turn["has_assistant"]=True


def job_events(c,sid,cutoff):
    labels={"queued":"已排队","planning":"选类目与模板","drafting":"开始备稿","imaging":"制作封面",
            "finishing":"校验成品","review":"已完成","needs_info":"产物待复核","no_match":"未匹配到模板","interrupted":"已中断","failed":"执行失败"}
    result=[]
    for key,slot,events in c.execute("""SELECT id,json_extract(data,'$.slot'),json_extract(data,'$.events')
                                       FROM jobs WHERE json_extract(data,'$.sessionId')=?""",(sid,)):
        if not events or slot not in (0,1,2):
            continue
        for i,event in enumerate(json.loads(events)):
            if not isinstance(event,dict):
                continue
            at=timestamp(event.get("at"))
            status=event.get("status")
            if not at or at>=cutoff or status not in labels:
                continue
            kind="progress"
            if i==0 and status=="queued":
                kind="start"
            elif status in ("review","needs_info","no_match"):
                kind="finish"
            elif status in ("failed","interrupted"):
                kind="error"
            progress=event.get("progress")
            text=progress if isinstance(progress,str) and progress else labels[status]
            result.append(dict(at=at,task="workflow:"+key,run=key,kind=kind,itemId="",text="ABC"[slot]+" 卡 · "+text))
    return result


def history_events(c,sid,cutoff):
    """Return events before the migration boundary for one verified workspace session."""
    cutoff=timestamp(cutoff)
    try:
        if not cutoff or str(uuid.UUID(sid))!=sid:
            return []
    except (ValueError,AttributeError,TypeError):
        return []
    if not c.execute("SELECT 1 FROM objects WHERE kind='sessions' AND id=?",(sid,)).fetchone():
        return []
    turns=read_turns(sid,cutoff)
    has_restrictions=any(t["restricted"] for t in turns)
    private_fragments={part for t in turns for part in t["blocked_text"]}
    receipts=[]
    for seq,task,reply,created in c.execute(
        "SELECT seq,task,reply,created FROM cli_turns WHERE session=? ORDER BY seq",(sid,)
    ):
        at=timestamp(created)
        if at and at<cutoff:
            receipts.append(dict(seq=seq,at=at,task=task,reply=reply or ""))
    # A successful CLI return is persisted shortly after the corresponding task_complete.
    # Prefer the nearest completion; failed/missing turns must not shift later task labels.
    for receipt in receipts:
        clock=datetime.fromisoformat(receipt["at"])
        candidates=[]
        for index,t in enumerate(turns):
            if "task" in t or not t.get("completed"):
                continue
            seconds=(clock-datetime.fromisoformat(t["end"])).total_seconds()
            public_reply="\n".join(e["text"] for e in t["events"] if e["kind"]=="assistant")
            same=bool(public_reply) and public_reply==receipt["reply"]
            if seconds>=-1 and (same or seconds<=30):
                candidates.append((not same,abs(seconds),index))
        if candidates:
            _,_,index=min(candidates)
            t=turns[index]
            t["task"]=receipt["task"]
        else:
            run=history_key(sid,"receipt:"+str(receipt["seq"]))
            # An unassociated aggregate reply has no per-item visibility metadata.
            t={"run":run,"task":receipt["task"],"restricted":has_restrictions,"events":[dict(at=receipt["at"],run=run,
               itemId="",kind="finish",text="已保存 Codex 回执")]}
            turns.append(t)
        if (not t["restricted"] and receipt["reply"] and not any(e["kind"]=="assistant" for e in t["events"])
                and not any(fragment in receipt["reply"] for fragment in private_fragments)):
            t["events"].insert(-1,dict(at=t.get("end",receipt["at"]),run=t["run"],itemId="",
                                       kind="assistant",text=receipt["reply"]))
    result=job_events(c,sid,cutoff)
    known={"draw-open","directive","draft","audit","image","result","compose","chat","repair-copy","template-rules"}
    for t in turns:
        task=t.get("task") or "cli"
        name,_,key=task.partition(":")
        if name not in known:
            task="cli"
        elif key:
            try:
                task=name+":"+str(uuid.UUID(key))
            except ValueError:
                task=name
        for index,event in enumerate(t["events"]):
            if event["kind"]=="assistant":
                event["itemId"]="msg-"+str(index)
            result.append(dict(event,task=task))
    return sorted(result,key=lambda row:row["at"])
