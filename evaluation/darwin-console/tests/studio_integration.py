"""Exercise the evaluation routes and the original Tuxu HTTP writes on an isolated database.
Usage: python tests/studio_integration.py /path/to/tuxu-workbench /path/to/qa-data [draw-id]
The source must contain a completed test draw. This test does not run Tuxu's model worker.
"""

import argparse
import json
import os
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile
import threading
from http.server import ThreadingHTTPServer

CONSOLE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CONSOLE))
import studio
import studio_bridge
import experiments
from common import Problem, save, read
from server import App


def check(source, qa, draw_id, temp):
    temp = Path(temp)
    data = temp / "图序测试库"
    data.mkdir()
    with sqlite3.connect(
        (qa / "workspace.sqlite3").resolve().as_uri() + "?mode=ro", uri=True
    ) as src, sqlite3.connect(data / "workspace.sqlite3") as dst:
        src.backup(dst)
    shutil.copytree(qa / "media", data / "media")
    os.environ["TUXU_DATA_DIR"] = str(data)
    sys.path.insert(0, str(source / "server"))
    import serve

    host = ThreadingHTTPServer(("127.0.0.1", 0), serve.Handler)
    thread = threading.Thread(target=host.serve_forever, daemon=True)
    thread.start()
    try:
        runs = temp / "评测库"
        app = App(runs)
        save(studio.home(runs) / "source.json", dict(data=str(data)))
        batches = app.dispatch("GET", "/api/studio/source")["draws"]
        draw_id = draw_id or next(d["draw_id"] for d in batches if d["ready"] == 3)
        # Give this isolated snapshot one fixture media asset in addition to the template source.
        asset_url = "/api/media/" + next((data / "media").glob("*.png")).name
        with sqlite3.connect(data / "workspace.sqlite3") as c:
            row = c.execute(
                "SELECT data FROM objects WHERE kind='draws' AND id=?", (draw_id,)
            ).fetchone()
            fixture_draw = json.loads(row[0])
            fixture_draw["customer"]["assets"]["验收图层"] = asset_url
            c.execute(
                "UPDATE objects SET data=? WHERE kind='draws' AND id=?",
                (json.dumps(fixture_draw), draw_id),
            )
        create = lambda: app.dispatch(
            "POST", "/api/studio/imports", dict(draw_id=draw_id)
        )["id"]
        key = create()
        assert create() == key
        folder = studio.directory(runs, key)
        url = "/api/studio/batches/" + key
        detail = lambda: app.dispatch("GET", url)
        post = lambda op, b: app.dispatch("POST", url + "/" + op, b)
        blind = detail()
        assert (
            "origins" not in blind and "verdict" not in blind and "handoff" not in blind
        )
        assert set(blind["cards"]) == set("ABC")
        vote = dict(
            reason="隔离验收：标题点出问题，正文写清复盘步骤，封面字数合适。",
            picks=dict(title="A", body="B", tags="C", image="B"),
        )
        post("draft", vote)
        assert detail()["review"]["reason"] == vote["reason"]
        try:
            post("confirm", dict(brief="提前确认"))
        except Problem as err:
            assert err.status == 409
        else:
            raise AssertionError("允许了提前确认")
        post("review", vote)
        assert post("review", dict(vote, reason="覆盖"))["reason"] == vote["reason"]
        after = detail()
        case = post("case", {})
        assert case == post("case", {})
        catalog = app.dispatch("GET", "/api/versions")
        run = experiments.create(
            runs,
            dict(
                case_id=case["case_id"],
                skill_a=catalog["skills"][0]["id"],
                skill_b=catalog["skills"][1]["id"],
                judge_version=catalog["default_judge"],
            ),
        )
        input_data = read(run / "private/source/reference.json")["data"]
        assert (
            input_data["studioBatchId"] == key
            and input_data["customerFacts"] == blind["facts"]
        )
        assert input_data["customerAssets"]["验收图层"] == asset_url
        assert asset_url in input_data["sourceImageUrls"]
        try:
            post("confirm", dict(brief="AI 仍未完成"))
        except Problem as err:
            assert err.status == 409
        else:
            raise AssertionError("未等待 AI 分歧")
        mock_ballot = {
            f: dict(prefer="tie", reason="隔离测试用票") for f in studio.FIELDS
        }
        save(folder / "verdict.json", mock_ballot)
        expected = post(
            "confirm",
            dict(
                brief="隔离验收：每张卡封面用客户确认的四字用语，正文依次写清复盘步骤。"
            ),
        )
        assert expected == post("confirm", dict(brief=expected["draw"]["brief"]))
        assert not (folder / "receipts.json").exists()
        transact = studio_bridge.service(f"http://127.0.0.1:{host.server_port}")

        # Test a lost reply after the host committed the draw, before the receipt was saved locally.
        def drop_reply(path, payload=None):
            val = transact(path, payload)
            if path == "draws":
                raise OSError("隔离验收模拟丢回执")
            return val

        try:
            studio_bridge.deliver(folder, drop_reply)
        except OSError:
            pass
        else:
            raise AssertionError("未覆盖部分写入")
        receipts = studio_bridge.deliver(folder, transact)
        assert receipts == studio_bridge.deliver(folder, transact)
        record = transact("records/" + receipts["compose"]["recordId"])
        assert record["sources"] == {
            f: after["origins"][v]["jobId"] for f, v in vote["picks"].items()
        }
        for f in ("title", "body", "tags"):
            assert record[f] == blind["cards"][vote["picks"][f]][f]
        assert (
            record["image"].split("/")[-1]
            == read(folder / "snapshot.json")["cards"][
                read(folder / "blind.json")["B"]
            ]["image"]
        )
        nextdraw = receipts["draw"]
        assert len(set(nextdraw["jobIds"])) == 3
        with sqlite3.connect(data / "workspace.sqlite3") as c:
            requests = c.execute(
                "SELECT count(*) FROM requests WHERE id=?",
                (expected["draw"]["requestId"],),
            ).fetchone()[0]
            assert requests == 1
            d = json.loads(
                c.execute(
                    "SELECT data FROM objects WHERE kind='draws' AND id=?",
                    (nextdraw["drawId"],),
                ).fetchone()[0]
            )
            assert (
                d["brief"] == expected["draw"]["brief"]
                and d["sessionId"] == expected["draw"]["sessionId"]
            )
            for slot, jid in enumerate(d["jobIds"]):
                j = transact("jobs/" + jid)
                assert j["status"] == "queued"
                # Replay already-finished fixture pixels to exercise ONLY the return import.
                old = transact(
                    "jobs/" + read(folder / "snapshot.json")["cards"][slot]["jobId"]
                )
                replay = {**old, **j, "status": "review"}
                c.execute(
                    "UPDATE jobs SET status='review',data=? WHERE id=?",
                    (json.dumps(replay), jid),
                )
        child = app.dispatch("POST", "/api/studio/imports", dict(draw_id=d["id"]))["id"]
        assert (
            detail()["handoff"] == expected
            and studio.detail(studio.directory(runs, child))["parent"] == key
        )
        nextp = studio.directory(runs, child)
        studio.review(nextp, dict(vote, picks=dict(vote["picks"], tags="none")), True)
        save(nextp / "verdict.json", mock_ballot)
        assert studio.confirm(nextp, dict(brief="只发再创作要求"))["compose"] is None
        print("PASS 只读导入、冻结、匿名四项选稿、草稿、揭盲、确认、版本实验输入")
        print(
            "PASS 图序原生 HTTP compose 和 draws、跨卡组合、丢失回执后重放、仅一个下批与三个排队任务"
        )
        print("PASS 测试回放的子批次能追溯父批次，选都不用时保留空项")
        print(
            json.dumps(
                dict(
                    batch=key,
                    case=case["case_id"],
                    receipts=receipts,
                    returned_batch=child,
                ),
                ensure_ascii=False,
            )
        )
    finally:
        host.shutdown()
        host.server_close()
        thread.join()


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("workbench", type=Path)
    ap.add_argument("qa", type=Path)
    ap.add_argument("draw_id", nargs="?")
    args = ap.parse_args()
    with tempfile.TemporaryDirectory() as td:
        check(args.workbench.resolve(), args.qa.resolve(), args.draw_id, td)
