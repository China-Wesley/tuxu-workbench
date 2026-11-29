"""Use a real local Codex CLI to create/resume a production thread without a model turn."""
import json
import os
from pathlib import Path
import sys
import tempfile
import time
from unittest.mock import patch
from uuid import UUID

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def run():
    import workflow
    from codex_session import agent
    from store import DATA, Problem, db, get, init, put, rows

    init()
    customer = dict(id="test", name="数学练习", category="教育", sub="高中", facts={})
    template = dict(id="math", name="数学笔记", category="教育", sub="高中",
                    renderSpec={"source":"test-image","note":{"title":"数学原文","body":"例题"}})
    with db(True) as c:
        put(c, "customers", customer)
        put(c, "templates", template)

    payload = dict(requestId="first", customerId=customer["id"], brief="请围绕二次函数撰写内容")
    started = time.monotonic()
    with patch.object(workflow, "cli", side_effect=AssertionError("submission ran inference")):
        first = workflow.submit(payload, True)
        assert len(first["jobIds"]) == 3
        assert first == workflow.submit(payload, True)
    duration_ms = round((time.monotonic()-started)*1000)
    sid = first["sessionId"]
    UUID(sid)
    with db() as c:
        assert get(c, "sessions", sid)["latestDrawId"] == first["drawId"]
        assert [x["id"] for x in rows(c, "sessions")] == [sid]
        assert [m["content"] for m in rows(c, "chat_messages")] == [payload["brief"]]
        assert c.execute("SELECT count(*) FROM cli_turns").fetchone()[0] == 0
        cards = [workflow.job(c, key) for key in first["jobIds"]]
        assert [j["slot"] for j in cards] == [0,1,2] and all(j["status"]=="queued" and j["sessionId"]==sid for j in cards)

    # The subprocess that issued thread/start has exited. A fresh CLI must resolve
    # the returned ID from its own rollout store before production can use exec resume.
    with agent() as (rpc, _, __):
        recovered = rpc(2, "thread/resume", dict(threadId=sid, cwd=str(DATA/"cli-workspace"),
                                                  approvalPolicy="never", sandbox="read-only"))
        assert recovered["thread"]["id"] == sid
    files = list(Path(os.environ["CODEX_HOME"]).glob("sessions/**/*.jsonl"))
    assert len(files)==1
    events=[json.loads(line) for line in files[0].read_text().splitlines() if line]
    items=[e["payload"] for e in events if e["type"]=="response_item"]
    assert any(i.get("role")=="user" and i.get("content")==[{"type":"input_text","text":payload["brief"]}] for i in items)
    try:
        workflow.submit(dict(payload,requestId="busy",sessionId=sid), True)
        raise AssertionError("second submission while active")
    except Problem as e:
        assert e.status == 409
    with patch.object(workflow, "start_production_thread", side_effect=AssertionError("opened a second thread")):
        for j in cards:workflow.save_job(j,"interrupted")
        one=workflow.submit(dict(payload, requestId="explicit-one", sessionId=sid, count=1), True)
        assert one["sessionId"]==sid and len(one["jobIds"])==1
    print(f"新会话提交用时 {duration_ms} ms。已用真实独立 CLI 进程恢复同一线程，原始输入持久化，缺省三张、指定一张，未调用模型。")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as temporary:
        home = Path(temporary)/"cli-home"
        home.mkdir()
        for name in ("OPENAI_API_KEY","CODEX_API_KEY","CHATGPT_API_KEY"):
            os.environ.pop(name,None)
        os.environ["CODEX_HOME"] = str(home)
        os.environ["TUXU_DATA_DIR"] = str(Path(temporary)/"workspace")
        run()
