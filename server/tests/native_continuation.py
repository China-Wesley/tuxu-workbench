"""Fork a locked real CLI history into a bound evaluation arm, using a local fake model."""
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import threading
import time
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


class LocalModel(BaseHTTPRequestHandler):
    calls = 0

    def log_message(self, *args):
        pass

    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        LocalModel.calls += 1
        content = {"type":"output_text","text":"fixture-answered-math","annotations":[]}
        message = {"id":"msg_local","type":"message","role":"assistant","status":"completed","content":[content]}
        response = dict(id="resp_local",object="response",created_at=int(time.time()),model="gpt-5.4",
                        status="completed",output=[message],usage={"input_tokens":4,"output_tokens":1,"total_tokens":5})
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        events = [
            {"type":"response.created","response":{**response,"status":"in_progress","output":[]}},
            {"type":"response.output_item.added","output_index":0,"item":{**message,"status":"in_progress","content":[]}},
            {"type":"response.output_text.delta","output_index":0,"content_index":0,"item_id":"msg_local","delta":content["text"]},
            {"type":"response.output_item.done","output_index":0,"item":message},
            {"type":"response.completed","response":response},
        ]
        for event in events:
            self.wfile.write(("data: "+json.dumps(event)+"\n\n").encode())


def check(directory, port):
    import native_continuation as continuation
    from codex_session import agent
    from providers import cli
    from store import DATA, db, get, init, put

    init()
    binary = shutil.which("codex")
    endpoint = f"http://127.0.0.1:{port}/v1"
    command = [binary, "-c",'model_provider="fixture"', "-c",'model_providers.fixture.name="Fixture"',
               "-c","model_providers.fixture.base_url="+json.dumps(endpoint), "-c",'model_providers.fixture.wire_api="responses"',
               "-c","model_providers.fixture.supports_websockets=false", "-c","model_providers.fixture.request_max_retries=0",
               "-c","model_providers.fixture.stream_max_retries=0"]
    wrapper = Path(os.environ["TUXU_CODEX_BIN"])
    wrapper.write_text(f"#!{sys.executable}\nimport os,sys\nos.execv({binary!r},{command!r}+sys.argv[1:])\n")
    wrapper.chmod(0o700)
    parent,answer,_ = cli(None,"fixture","fixture-question-math",model="gpt-5.4")
    assert answer == "fixture-answered-math"
    assert continuation.native_for(None) is None
    assert continuation.native_for(parent) == parent
    options = dict(cwd=str(DATA/"cli-workspace"),sandbox="read-only",approvalPolicy="never")
    with agent() as (owner, _, __):
        owner(2,"thread/resume",dict(options,threadId=parent))
        with db(True) as c:
            put(c,"sessions",{"id":parent,"evaluationRunId":"evaluation"})
            put(c,"production_eval_runs",{"id":"evaluation","mode":"paired","arms":{"A":{"sessionId":"other"}}})
        assert continuation.fork_idle_evaluation(parent,parent) is None
        with db(True) as c:
            put(c,"production_eval_runs",{"id":"evaluation","mode":"single","arms":{"A":{"sessionId":parent}}})
        assert continuation.fork_idle_evaluation(parent,parent) is None
        with db(True) as c:
            put(c,"production_eval_runs",{"id":"evaluation","mode":"paired","arms":{"A":{"sessionId":parent}}})
        assert continuation.fork_idle_evaluation(parent,str(uuid4())) is None
        with ThreadPoolExecutor(max_workers=2) as workers:
            children = list(workers.map(lambda _:continuation.fork_idle_evaluation(parent,parent), range(2)))
        child = children[0]
        assert child and child != parent and children == [child, child]
        assert continuation.native_for(parent) == child
        with db() as c:
            links = get(c,"sessions",parent)["nativeContinuations"]
            assert len(links) == 1 and links[0]["parentId"] == parent and links[0]["threadId"] == child
        with agent() as (reader, _, __):
            metadata = reader(2,"thread/read",{"threadId":child,"includeTurns":False})["thread"]
            assert metadata["forkedFromId"] == parent and metadata["cwd"] == options["cwd"]
            history = reader(3,"thread/turns/list",{"threadId":child,"itemsView":"full"})["data"]
            assert any(t["id"] == links[0]["throughTurnId"] for t in history)
            assert "fixture-question-math" in json.dumps(history) and "fixture-answered-math" in json.dumps(history)
            # The public provider entry point must recover a conflict even on a
            # mapped child, write its receipt against the logical session, and
            # use the same new native branch for the following step.
            reader(4, "thread/resume", dict(options,threadId=child))
            receipt = cli(parent,"fixture-continue","继续这张卡",model="gpt-5.4")
            assert receipt == (parent,"fixture-answered-math",None)
        grandchild = continuation.native_for(parent)
        assert grandchild not in (parent,child)
        assert cli(parent,"fixture-next","下一道工序",model="gpt-5.4")[0] == parent
        assert continuation.native_for(parent) == grandchild
        with db() as c:
            chain = get(c,"sessions",parent)["nativeContinuations"]
            assert [(l["parentId"],l["threadId"]) for l in chain] == [(parent,child),(child,grandchild)]
            assert c.execute("SELECT count(*) FROM cli_turns WHERE session=?", (parent,)).fetchone()[0] == 3
    assert LocalModel.calls == 3
    for cwd, status, turn_state in [(directory,"idle","completed"),(DATA/"cli-workspace","active","completed"),
                                   (DATA/"cli-workspace","notLoaded","inProgress")]:
        def snapshot(method, params):
            if method == "thread/read":
                return {"thread":{"id":parent,"cwd":str(cwd),"status":{"type":status}}}
            return {"data":[{"id":"turn","status":turn_state}]}
        assert continuation._idle_tip(snapshot,parent,DATA/"cli-workspace") is None
    print("通过：双向核验评测绑定、工作目录和回合状态，锁定历史末回合，两个并行重试复用同一个真实子线程，保留原提问和回复。")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        home = root/"cli-home"
        home.mkdir()
        os.environ.update(CODEX_HOME=str(home),TUXU_DATA_DIR=str(root/"data"),TUXU_CODEX_BIN=str(root/"wrapper"))
        for key in ("OPENAI_API_KEY","CODEX_API_KEY","CHATGPT_API_KEY"):
            os.environ.pop(key, None)
        with ThreadingHTTPServer(("127.0.0.1",0),LocalModel) as model:
            threading.Thread(target=model.serve_forever,daemon=True).start()
            try:
                check(root, model.server_port)
            finally:
                model.shutdown()
