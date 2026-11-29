"""Run only the two original Tuxu writes against a private fixture copy."""

import argparse
import shutil
import sqlite3
import threading
from http.server import ThreadingHTTPServer
from common import *
import studio
import studio_bridge


def initialize(runs, workbench, fixture):
    base = studio.home(runs)
    data = base / "preview-data"
    source = fixture.resolve()
    need((workbench / "server/serve.py").is_file(), "找不到图序工作台")
    with filelock(base / "preview-init.lock"):
        config = dict(
            python=sys.executable,
            workbench=str(workbench.resolve()),
            source=str(source),
        )
        old = read(base / "preview-config.json")
        need(not old or old == config, "此任务库已经绑定另一验证副本", 409)
        if not data.exists():
            with tempfile.TemporaryDirectory(dir=base) as td:
                target = Path(td) / "data"
                target.mkdir()
                with studio.database(source) as original, sqlite3.connect(
                    target / "workspace.sqlite3"
                ) as copy:
                    original.backup(copy)
                shutil.copytree(source / "media", target / "media")
                os.rename(target, data)
        save(base / "preview-config.json", config)


def deliver(runs, batch):
    base = studio.home(runs)
    p = studio.directory(runs, batch)
    need(read(p / "snapshot.json")["sample"], "此入口仅供验收样本使用")
    config = read(base / "preview-config.json")
    os.environ["TUXU_DATA_DIR"] = str((base / "preview-data").resolve())
    sys.path.insert(0, str(Path(config["workbench"]) / "server"))
    import serve

    token = uid()

    class Preview(serve.Handler):
        def serve(self, post):
            if self.headers.get("X-Eval-Preview") != token or (
                post
                and self.path not in ("/api/workspace/compose", "/api/workspace/draws")
            ):
                return self.send_error(403)
            return super().serve(post)

    with ThreadingHTTPServer(("127.0.0.1", 0), Preview) as host:
        worker = threading.Thread(target=host.serve_forever, daemon=True)
        worker.start()
        try:
            request = studio_bridge.service(
                f"http://127.0.0.1:{host.server_port}", {"X-Eval-Preview": token}
            )
            return studio_bridge.deliver(p, request, "preview-receipts.json")
        finally:
            host.shutdown()
            worker.join()


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("action", choices=("init", "deliver"))
    ap.add_argument("--runs", type=Path, default=CONSOLE / "runs")
    ap.add_argument("--workbench", type=Path)
    ap.add_argument("--fixture", type=Path)
    ap.add_argument("--batch")
    args = ap.parse_args()
    if args.action == "init":
        if not args.workbench or not args.fixture:
            ap.error("--workbench 和 --fixture 必填")
        initialize(args.runs, args.workbench, args.fixture)
    else:
        print(json.dumps(deliver(args.runs, args.batch), ensure_ascii=False))
