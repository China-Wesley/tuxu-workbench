"""Exercise workbench-only CLI historical replay without touching real sessions."""
import json
import os
import sys
import tempfile
import uuid
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))


def run():
    from cli_history import history_events
    from store import DATA, db, init, put

    init()
    sid,foreign,job=(str(uuid.uuid4()) for _ in range(3))
    at=lambda s:f"2026-10-28T10:{s}.000Z"
    folder=Path(os.environ["CODEX_HOME"])/"sessions"/"2026"/"10"/"28"
    folder.mkdir(parents=True)
    path=folder/("rollout-2026-10-28-"+sid+".jsonl")
    def row(t,typ,**payload):
        return {"timestamp":at(t),"type":typ,"payload":payload}
    metadata=row("00:00","session_meta",id=sid,cwd=str(DATA/"cli-workspace"))
    records=[metadata,
             row("00:01","event_msg",type="task_started",turn_id="t1"),
             row("00:02","response_item",type="message",role="user",content=[{"type":"input_text","text":"PRIVATE prompt"}]),
             row("00:03","response_item",type="reasoning",summary=[{"text":"PRIVATE reasoning"}]),
             row("00:04","response_item",type="message",role="assistant",channel="analysis",content=[{"type":"output_text","text":"PRIVATE analysis"}]),
             row("00:05","response_item",type="function_call",call_id="tool",name="imagegen",arguments="PRIVATE args"),
             row("00:06","response_item",type="function_call_output",call_id="tool",output="PRIVATE stdout"),
             row("00:07","response_item",type="message",role="assistant",phase="final_answer",content=[{"type":"output_text","text":"第一轮回执"}]),
             row("00:07","event_msg",type="agent_message",message="第一轮回执"),
             row("00:08","event_msg",type="task_complete",last_agent_message="第一轮回执"),
             row("01:01","event_msg",type="task_started",turn_id="t2"),
             row("01:02","event_msg",type="agent_message",message="旧格式助手输出"),
             row("01:03","event_msg",type="task_complete"),
             row("20:00","event_msg",type="task_started",turn_id="new"),
             row("20:01","response_item",type="message",role="assistant",content=[{"type":"output_text","text":"超出截止时间"}])]
    def write():
        path.write_text("".join(json.dumps(e)+"\n" for e in records))
    write()
    with db(True) as c:
        for session in (sid,foreign):
            put(c,"sessions",dict(id=session,created=at("00:00")))
        turns=[(sid,"image:"+job,"第一轮回执",at("00:10")),
               (sid,"directive:"+job,"旧格式助手输出",at("01:05")),
               (sid,"draft:"+job,"独立存档回执",at("05:10")),
               (foreign,"chat","其他会话回执",at("01:00"))]
        c.executemany("INSERT INTO cli_turns(session,task,reply,created) VALUES (?,?,?,?)",turns)
        events=history_events(c,sid,at("15:00"))
        assert events==history_events(c,sid,at("15:00"))
        assert [e["at"] for e in events]==sorted(e["at"] for e in events)
        text=json.dumps(events,ensure_ascii=False)
        assert all(word not in text for word in ("PRIVATE","超出截止时间","其他会话回执"))
        expected={"第一轮回执":"image","旧格式助手输出":"directive","独立存档回执":"draft"}
        for output,task in expected.items():
            matches=[e for e in events if e["kind"]=="assistant" and e["text"]==output]
            assert len(matches)==1 and matches[0]["task"]==task+":"+job
        assert len({e["run"] for e in events})==3
        assert [e["text"] for e in events if e["kind"]=="tool"]==["ImageGen 制图已开始","ImageGen 制图已返回"]
        history=[dict(at=at("00:00"),status="queued"),dict(at=at("00:03"),status="planning",progress="正在选类目"),
                 dict(at=at("09:27"),status="review"),dict(at=at("18:05"),status="failed",progress="超出截止时间")]
        job_data=json.dumps(dict(sessionId=sid,slot=1,events=history))
        c.execute("INSERT INTO jobs VALUES(?,?,?,?,?)",(job,job,"review",job_data,at("18:05")))
        trace=[e for e in history_events(c,sid,at("15:00")) if e["task"]=="workflow:"+job]
        assert [e["kind"] for e in trace]==["start","progress","finish"] and trace[1]["text"]=="B 卡 · 正在选类目"
        for bad in (dict(id=foreign,cwd=str(DATA/"cli-workspace")), dict(id=sid,cwd="/somewhere-else")):
            records[0]=row("00:00","session_meta",**bad)
            write()
            fallback=[e for e in history_events(c,sid,at("15:00")) if not e["task"].startswith("workflow:")]
            assert len(fallback)==6 and all(e["kind"] in ("assistant","finish") for e in fallback)
        assert not history_events(c,"../"+sid,at("15:00"))
        moderated=str(uuid.uuid4())
        put(c,"sessions",dict(id=moderated,created=at("00:00")))
        def assistant(t,item_id,text,**fields):
            return row(t,"response_item",type="message",role="assistant",id=item_id,
                       content=[dict(type="output_text",text=text)],**fields)
        items=[
            row("00:00","session_meta",id=moderated,cwd=str(DATA/"cli-workspace")),
            row("00:01","event_msg",type="task_started",turn_id="moderated-1"),
            assistant("00:02","public","允许的阶段答复",phase="partial_answer",moderation={"display":{"mode":"show"}}),
            row("00:03","event_msg",type="agent_message",message="HIDE_THIS"),
            assistant("00:03","masked","HIDE_THIS",moderation={"display":{"mode":"hide"}}),
            assistant("00:04","revoked","STALE_FRAGMENT",phase="partial_answer"),
            row("00:04","event_msg",type="agent_message",id="revoked",message="BLOCK_THIS",moderation={"display":{"mode":"block"}}),
            row("00:05","response_item",type="function_call",name="functions.read_table",call_id="safe",arguments="SECRET_ARGS"),
            row("00:06","response_item",type="function_call_output",call_id="safe",output="SECRET_OUTPUT"),
            row("00:07","response_item",type="function_call",name="do thing(SECRET_NAME)",call_id="bad",arguments="SECRET_ARGS"),
            row("00:08","event_msg",type="task_complete"),
            row("01:00","event_msg",type="task_started",turn_id="moderated-2"),
            assistant("01:01","fallback","CONFIDENTIAL",moderation={"moderated":True}),
            row("01:01","event_msg",type="agent_message",message="CONFIDENTIAL"),
            row("01:02","event_msg",type="task_complete")]
        (folder/("rollout-2026-10-28-"+moderated+".jsonl")).write_text("".join(json.dumps(e)+"\n" for e in items))
        c.executemany("INSERT INTO cli_turns(session,task,reply,created) VALUES(?,?,?,?)",[
            (moderated,"chat","允许的阶段答复\nHIDE_THIS\nBLOCK_THIS",at("00:09")),
            (moderated,"audit","CONFIDENTIAL",at("01:04")),
            (moderated,"draft","CONFIDENTIAL",at("04:00"))])
        filtered=history_events(c,moderated,at("15:00"))
        assert [e["text"] for e in filtered if e["kind"]=="assistant"]==["允许的阶段答复"]
        serialized=json.dumps(filtered,ensure_ascii=False)
        assert all(s not in serialized for s in ("HIDE_THIS","BLOCK_THIS","STALE_FRAGMENT","CONFIDENTIAL","SECRET"))
        assert [e["text"] for e in filtered if e["kind"]=="tool"]==[
            "工具 functions.read_table · 已开始","工具 functions.read_table · 已返回","工具调用已开始"]
    print("通过历史回放、截止时间、重复消除、任务回执匹配、私有字段过滤、跨会话与目录隔离、缺失文件回退。")


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as root:
        os.environ["CODEX_HOME"]=root+"/codex"
        os.environ["TUXU_DATA_DIR"]=root+"/workbench"
        run()
