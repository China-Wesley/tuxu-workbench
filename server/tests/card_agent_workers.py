"""Run the actual submit/worker/retry path across two isolated application processes."""
from collections import Counter
from contextlib import ExitStack
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
from unittest.mock import patch
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def until(check, message):
    end = time.monotonic() + 10
    while time.monotonic() < end:
        if check():
            return
        time.sleep(.025)
    raise AssertionError(message)


def fixtures(work, run):
    from PIL import Image
    from store import DATA, db, dump, png
    all_slots = {key: i for i, key in enumerate(run["jobIds"])}
    parent = run["sessionId"]

    def fork(draw, jobs):
        assert draw["sessionId"] == parent and draw["cardExecution"] == "subagents"
        agents = {}
        with db(True) as c:
            for j in jobs:
                key = j["id"]
                agent = {"threadId": str(uuid4()), "parentThreadId": parent}
                # A UNIQUE constraint detects accidental duplicate dispatch or rebound children.
                c.execute("INSERT INTO test_forks VALUES(?,?,?)", (key, parent, agent["threadId"]))
                agents[key] = agent
        return agents

    def cli(sid, task, prompt, images=(), **opts):
        kind, key, *_ = task.split(":")
        with db(True) as c:
            c.execute("INSERT INTO test_calls VALUES(?,?,?)", (sid, task, opts.get("parent_session")))
            calls = c.execute("SELECT COUNT(*) FROM test_calls WHERE task=?", (task,)).fetchone()[0]
            if key in all_slots and kind in {"draft", "audit", "repair-copy", "image", "result"}:
                card = work.job(c, key)
                assert card["cardAgent"]["threadId"] == sid and opts.get("parent_session") == parent, (card, task, sid)
        if kind == "directions":
            answer = {letter: f"方向 {letter}" for letter in "ABC"}
        elif kind == "directive":
            letter = "ABC"[all_slots.get(key, 0)]
            answer = dict(action="prepare_card", card=letter, focus=f"方向 {letter}")
        elif kind == "draft":
            if key in all_slots and not (DATA/"release").is_file():
                # Each held subprocess has a distinguishable native-thread ID and PID.
                subprocess.run([sys.executable, "-B", __file__, "held-turn", sid], check=True, timeout=14)
            label = "ABC"[all_slots.get(key, 0)]
            answer = dict(note=dict(title="条件变化 " + label, body=f"{label} 卡逐步核对条件。", tags=["数学"]), warnings=[],
                          layers=[dict(id="L01", action="text", text="条件变化")])
        elif kind == "audit":
            correction = key in all_slots and all_slots[key] == 0 and calls == 1
            answer = dict(ok=not correction, issues=[dict(field="title", reason="标题需写明数学条件")] if correction else [])
        elif kind == "repair-copy":
            answer = dict(title="数学条件变化")
        elif kind == "image":
            assert images and all(p.is_file() for p in images)
            if key in all_slots and all_slots[key] == 1 and calls == 1:
                (DATA/"image-waiting").touch()
                threading.Event().wait(30)
                raise AssertionError("fixture process should have exited mid-image")
            shade = ("pink", "orange", "green")[all_slots.get(key, 0)]
            output = png(Image.new("RGB", (120, 100), shade))
            return sid, "已成图", dict(threadId=sid, task=task, image=output)
        elif kind == "result":
            answer = "已记录"
        else:
            raise AssertionError("unexpected provider task: " + task)
        return sid, dump(answer) if isinstance(answer, dict) else answer, None

    def select_category(paths, *args, **kwargs):
        with db(True) as c:
            c.execute("INSERT INTO test_calls VALUES('Jev','select-category',NULL)")
        return dict(path=paths[0], choice="C001")

    def select(pool, customer, focus, *args, **kwargs):
        with db(True) as c:
            c.execute("INSERT INTO test_calls VALUES('Jev',?,NULL)", ("select:" + focus,))
        return pool[0], dict(choice="T001")

    stack = ExitStack()
    for name, replacement in [
        ("cli", cli), ("ensure_card_agents", fork), ("select_category", select_category), ("select", select),
        ("service_key", lambda name: "fixture"), ("render", lambda spec, image, ops, *args, **kwargs: (image, 0)),
        ("checks", lambda *args: ([dict(id="L01", match=True)], {"provider": "fixture"})),
    ]:
        stack.enter_context(patch.object(work, name, replacement))
    return stack


def cards(run):
    import workflow
    from store import db
    with db() as c:
        return [workflow.job(c, key) for key in run["jobIds"]]


def phase_start():
    import workflow as w
    from PIL import Image
    from store import DATA, db, dump, get, init, png, put, rows
    init()
    source = png(Image.new("RGB", (120, 100), "beige"))
    layer = dict(id="L01", kind="text", text="原题", replaceable=True, required=False, customerField="",
                 maxChars=18, maxLines=2, x=10, y=10, width=80, height=52, image=source)
    spec = dict(source=source, size=[120,100], note=dict(title="参考笔记", body="原文", tags=["数学"]), layers=[layer])
    customer = dict(id="client", name="习题课", category="教育", sub="数学", facts={}, assets={})
    template = dict(id="template", name="练习", category="教育", sub="数学", renderSpec=spec,
                    replacementRules=dict(cover="更新 @L01", note="保留笔记结构"))
    with db(True) as c:
        put(c, "customers", customer)
        put(c, "templates", template)
        c.execute("CREATE TABLE test_forks(job TEXT PRIMARY KEY, parent TEXT, child TEXT UNIQUE)")
        c.execute("CREATE TABLE test_calls(thread TEXT, task TEXT, parent TEXT)")
    parent = str(uuid4())
    params = dict(requestId="three", customerId="client", brief="做三份数学图文")
    with patch.object(w, "start_production_thread", return_value=parent) as start:
        run = w.submit(params, True, config_snapshot=None)
        assert run == w.submit(params, True, config_snapshot=None)
        start.assert_called_once()
    (DATA/"fixture-run").write_text(dump(run))
    (DATA/"held-turns").mkdir()
    with db() as c:
        assert [s["id"] for s in rows(c, "sessions")] == [parent]
        assert get(c, "draws", run["drawId"])["cardExecution"] == "subagents"
    with fixtures(w, run):
        w.recover()
        w.recover()
        held = DATA/"held-turns"
        until(lambda: len(list(held.iterdir())) == 3, "three card turns did not overlap: " + str(run["jobIds"]))
        bound = cards(run)
        children = {j["cardAgent"]["threadId"] for j in bound}
        assert len(children) == 3 and parent not in children
        assert {p.stem for p in held.iterdir()} == children
        for p in held.iterdir():
            os.kill(int(p.suffix[1:]), 0)
        # The parent is free while the three independent children are waiting.
        with w.gate("session:" + parent, False):
            assert all(j["sessionId"] == j["cardAgent"]["parentThreadId"] == parent for j in bound)
        (DATA/"release").touch()
        until(lambda: (DATA/"image-waiting").exists() and [j["status"] for j in cards(run)] == ["review", "imaging", "review"],
              "siblings did not finish while B was in flight")
        snapshots = [j for j in cards(run) if j["slot"] in (0, 2)]
        (DATA/"completed").write_text(dump(snapshots))
        # All writes above are committed. Process death during B must leave no automatic model resubmission.
        os._exit(0)


def phase_resume():
    import serve
    import workflow as w
    from store import DATA, db, get, init
    init()
    run = json.loads((DATA/"fixture-run").read_text())
    keys = run["jobIds"]
    done = json.loads((DATA/"completed").read_text())
    with fixtures(w, run):
        w.recover()
        jobs = cards(run)
        assert [j["status"] for j in jobs] == ["review", "interrupted", "review"]
        assert [jobs[i] for i in (0,2)] == done
        expected_child = jobs[1]["cardAgent"]["threadId"]
        with db() as c:
            before = list(c.execute("SELECT thread,task FROM test_calls ORDER BY rowid"))
        assert not w.consume_one()
        serve.route("/api/workspace/jobs/" + keys[1] + "/retry", {})
        until(lambda: cards(run)[1]["status"] == "review", "B did not resume")
        jobs = cards(run)
        assert [jobs[i] for i in (0,2)] == done and jobs[1]["cardAgent"]["threadId"] == expected_child
        with db() as c:
            entries = list(c.execute("SELECT thread,task FROM test_calls ORDER BY rowid"))
            assert len(list(c.execute("SELECT * FROM test_forks"))) == 3
        assert entries[len(before):] == [(expected_child, "image:" + keys[1]), (expected_child, "result:" + keys[1])]
        counts = Counter(task for _, task in entries)
        assert counts["select-category"] == counts["directions:" + run["drawId"]] == 1
        assert {task: n for task, n in counts.items() if task.startswith("select:")} == {
            "select:方向 " + letter: 1 for letter in "ABC"}
        for i, j in enumerate(jobs):
            sid, key = j["cardAgent"]["threadId"], j["id"]
            assert counts["draft:"+key] == counts["result:"+key] == 1
            assert counts["image:"+key] == (2 if i == 1 else 1)
            assert j["plan"]["receipt"] == j["imageReceipt"]["threadId"] == j["result"]["generationThread"] == sid
            assert j["plan"]["note"]["body"] == "ABC"[i] + " 卡逐步核对条件。"
        assert len({j["result"]["image"] for j in jobs}) == 3
        assert counts["repair-copy:"+keys[0]] == 1
        # Exercise the existing render-only path used by each evaluated A/B arm.
        with db() as c:
            fixed = dict(customer=get(c,"customers","client"), template=get(c,"templates","template"),
                         renderOnly=True, evaluationRunId="pr-fixture")
        single = str(uuid4())
        with patch.object(w, "start_production_thread", return_value=single):
            solo = w.submit(dict(requestId="one", customerId="client", templateId="template", count=1, brief="评测"),
                            True, case_input=fixed, config_snapshot=None)
        until(lambda: cards(solo)[0]["status"] == "review", "single evaluated card did not finish")
        one = cards(solo)[0]
        assert "cardAgent" not in one and one["sessionId"] == one["imageReceipt"]["threadId"] == single
        with db() as c:
            assert get(c, "draws", solo["drawId"]).get("cardExecution") != "subagents"
            assert c.execute("SELECT count(*) FROM test_forks").fetchone()[0] == 3
    print("通过：三卡独立子线程同时在途，父会话锁可用；一张中断不影响其他卡，重启后只续该卡原线程和原进度；单卡评测继续走原会话。", flush=True)


def phase_parent_faults():
    """A sibling never pays for an implicit retry of a failed shared parent operation."""
    import serve
    import workflow as w
    from store import Problem, dump

    for fault in ("directions", "partial-dispatch"):
        parent = str(uuid4())
        with patch.object(w, "start_production_thread", return_value=parent):
            run = w.submit(dict(requestId=fault, customerId="client", templateId="template", brief="方向分组"),
                           True, config_snapshot=None)
        a, b, c = run["jobIds"]
        dispatches, completed, directions = [], [], []

        def supervisor(sid, task, prompt, **options):
            assert sid == parent and task == "directions:" + run["drawId"]
            directions.append(task)
            if fault == "directions" and len(directions) == 1:
                raise Problem("隔离故障：规划方向回执中断", 502)
            return sid, dump(dict(A="角度 A", B="角度 B", C="角度 C")), None

        def fork(draw, waiting):
            keys = [j["id"] for j in waiting]
            dispatches.append(keys)
            if fault == "partial-dispatch" and len(dispatches) == 1:
                exc = Problem("隔离故障：只收到 B 的子线程回执", 502)
                exc.verified_agents = {b: dict(parentThreadId=parent, threadId=str(uuid4()))}
                raise exc
            return {key: dict(parentThreadId=parent, threadId=str(uuid4())) for key in keys}

        def finish(j, draw, previous):
            assert j["cardAgent"]["parentThreadId"] == parent and j["directive"]["focus"] == "角度 " + "ABC"[j["slot"]]
            completed.append(j["id"])
            w.save_job(j, "review")

        with patch.object(w, "cli", supervisor), patch.object(w, "ensure_card_agents", fork), patch.object(w, "generate_card", finish):
            assert w.consume_one()
            if fault == "partial-dispatch":
                # Although A initiated the parent call, only B has a verified receipt.
                assert w.consume_one()
            first = cards(run)
            assert [j["status"] for j in first] == (["failed"] * 3 if fault == "directions" else ["failed", "review", "failed"])
            assert not w.consume_one() and not w.consume_one()
            assert len(directions) == 1
            assert dispatches == ([] if fault == "directions" else [[a, b, c]])
            assert all("隔离故障" in j["error"] for j in first if j["status"] == "failed")
            serve.route("/api/workspace/jobs/" + c + "/retry", {})
            assert w.consume_one() and not w.consume_one()
            after = cards(run)
            assert after[:2] == first[:2] and after[2]["status"] == "review"
            assert completed == ([c] if fault == "directions" else [b, c])
            assert dispatches == ([[c]] if fault == "directions" else [[a, b, c], [c]])
            assert len(directions) == (2 if fault == "directions" else 1)
    print("通过：父规划失败只调用一次；部分派发仅放行有回执的卡，显式重试只分派指定卡。")


if __name__ == "__main__":
    if sys.argv[1:2] == ["held-turn"]:
        root = Path(os.environ["TUXU_DATA_DIR"])
        (root/"held-turns"/f"{sys.argv[2]}.{os.getpid()}").touch()
        until(lambda: (root/"release").exists(), "turn barrier timed out")
    elif sys.argv[1:] == ["start"]:
        phase_start()
    elif sys.argv[1:] == ["resume"]:
        phase_resume()
    elif sys.argv[1:] == ["parent-faults"]:
        phase_parent_faults()
    else:
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ, TUXU_DATA_DIR=tmp, TUXU_CODEX_BIN=os.devnull, TUXU_PRODUCTION_WORKERS="3",
                       CODEX_HOME=str(Path(tmp)/"no-credentials"))
            for step in ("start", "resume", "parent-faults"):
                subprocess.run([sys.executable, "-B", __file__, step], check=True, env=env, timeout=40)
