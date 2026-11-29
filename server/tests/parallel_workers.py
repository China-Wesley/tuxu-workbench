"""Exercise the production worker pool against isolated SQLite and real child processes."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch
from uuid import uuid4

SERVER = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SERVER))

CLI = """#!/usr/bin/env python3
import fcntl,json,os,pathlib,sys,time
root=pathlib.Path(os.environ['TUXU_DATA_DIR'])
sid=sys.argv[sys.argv.index('resume')+1]
prompt=sys.stdin.read()
data=json.loads(prompt[prompt.index('{'):])
key=data['id']
lock=(root/sid).open('a')
try: fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
except BlockingIOError:
    (root/'overlap').touch()
    sys.exit(12)
(root/'calls'/f'{key}.{os.getpid()}').touch()
def event(kind,**options):print(json.dumps(dict(type=kind,**options)),flush=True)
event('thread.started',thread_id=sid)
event('turn.started')
if key in ('card-a','eval-a','eval-b'):
    deadline=time.monotonic()+10
    while not (root/'release').exists() and time.monotonic()<deadline:time.sleep(.01)
    if not (root/'release').exists():sys.exit(13)
if key=='retry' and not (root/'retried').exists():sys.exit(14)
event('item.completed',item={'type':'agent_message','id':'output','text':'完成'})
event('turn.completed')
"""


def wait_until(test, message):
    deadline = time.monotonic() + 12
    while time.monotonic() < deadline:
        if test():
            return
        time.sleep(.025)
    raise AssertionError(message)


def verify():
    import fcntl
    import providers
    import serve
    import workflow
    from store import DATA, db, dump, get, init, now, put

    init()
    binary = Path(os.environ["TUXU_CODEX_BIN"])
    binary.write_text(CLI)
    binary.chmod(0o700)
    calls = DATA/"calls"
    calls.mkdir()
    sessions = [str(uuid4()) for _ in range(6)]
    normal, arm_a, arm_b, chatting, retry, recovered = sessions
    checkout = {}

    def put_card(c, sid, key, slot=0, status="queued"):
        job = dict(id=key, sessionId=sid, slot=slot, status=status, drawId=sid, updated=now())
        c.execute("INSERT INTO jobs VALUES(?,?,?,?,?)", (key, key, status, dump(job), job["updated"]))

    with db(True) as c:
        for sid in sessions:
            put(c, "sessions", dict(id=sid))
            put(c, "draws", dict(id=sid))
        put_card(c, chatting, "after-chat")
        for i, key in enumerate(("card-a","card-b","card-c")):
            put_card(c, normal, key, i)
        put_card(c, arm_a, "eval-a")
        put_card(c, arm_b, "eval-b")
        put_card(c, recovered, "in-flight", status="imaging")
        for key in ("acknowledged","ambiguous"):
            put(c, "records", dict(id=key, sessionSync="syncing", sessionId=recovered))
        c.execute("INSERT INTO cli_turns(session,task,reply,created) VALUES(?,?,?,?)",
                  (recovered, "compose:acknowledged", "完成", now()))

    # The normal service entry point must reject a second owner of this queue.
    with (DATA/"worker.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        other = subprocess.run([sys.executable, "-B", str(SERVER/"serve.py"), "--port", "0"],
                               capture_output=True, text=True, timeout=10)
        assert other.returncode != 0 and "已有服务运行" in other.stderr

    def produce(job):
        providers.cli(job["sessionId"], "test:"+job["id"], dump({"id":job["id"]}))
        workflow.save_job(job, "review")

    def status(key):
        with db() as c:
            return workflow.job(c, key)["status"]

    with patch.object(workflow, "produce", produce):
        with workflow.gate("session:"+chatting, True):
            workflow.recover()
            workflow.recover()
            assert len(workflow._workers) == 3 and all(w.is_alive() for w in workflow._workers)
            wait_until(lambda:len(list(calls.iterdir()))==3, "the three independent CLI processes did not overlap")
            running = [f.name.split(".") for f in calls.iterdir()]
            assert {name for name, pid in running} == {"card-a","eval-a","eval-b"}
            for _, pid in running:
                os.kill(int(pid), 0)
            assert status("card-b") == status("card-c") == status("after-chat") == "queued"
            assert status("in-flight") == "interrupted"
            with db(True) as c:
                assert get(c, "records", "acknowledged")["sessionSync"] == "done"
                assert get(c, "records", "ambiguous")["sessionSync"] == "failed"
                put_card(c, retry, "retry")
                put(c, "records", dict(id="new-compose", sessionId=normal, sessionSync="pending"))
            (DATA/"release").touch()
        workflow.WAKE.set()
        wait_until(lambda:status("retry")=="failed", "failure was not persisted")
        (DATA/"retried").touch()
        serve.route("/api/workspace/jobs/retry/retry", {})
        for key in ("card-a","card-b","card-c","eval-a","eval-b","after-chat","retry"):
            wait_until(lambda:status(key)=="review", key+" did not reach review")
        def synced():
            with db() as c:
                return get(c, "records", "new-compose")["sessionSync"]=="done"
        wait_until(synced, "composition did not receive a CLI receipt")
        with db() as c:
            order = [row[0] for row in c.execute("SELECT task FROM cli_turns WHERE session=? ORDER BY seq", (normal,))]
        assert [x for x in order if x.startswith("test:")]==["test:card-a","test:card-b","test:card-c"]
        assert order.count("compose:new-compose")==1
        for entry in calls.iterdir():
            name = entry.name.split(".")[0]
            checkout[name] = checkout.get(name, 0) + 1
        assert checkout=={"card-a":1,"card-b":1,"card-c":1,"eval-a":1,"eval-b":1,
                          "after-chat":1,"new-compose":1,"retry":2}
        assert not (DATA/"overlap").exists()
    print("通过：普通生产和评测两臂的三个独立 CLI 进程同时在场，同会话三卡顺序、显式重试、聊天互斥、组合回写、重启与单例校验通过。")


if __name__ == "__main__":
    if "child" in sys.argv:
        verify()
    else:
        # Let the test service's daemon workers exit before removing their data.
        with tempfile.TemporaryDirectory() as directory:
            env = {**os.environ, "TUXU_DATA_DIR":directory, "TUXU_CODEX_BIN":str(Path(directory)/"cli"),
                   "TUXU_PRODUCTION_WORKERS":"3", "CODEX_HOME":str(Path(directory)/"auth-free")}
            subprocess.run([sys.executable, "-B", __file__, "child"], env=env, check=True, timeout=45)
