"""The evaluation and knowledge service distributed inside the Tuxu workbench."""

import argparse
from pathlib import Path
import fcntl
import http.server
import http.client
import json
import os
import shutil
import signal
import sys
import tempfile
import threading
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent
HOST = ROOT.parent


def main():
    args = argparse.ArgumentParser()
    args.add_argument("--data", type=Path, required=True)
    args.add_argument("--workbench-port", type=int, required=True)
    args.add_argument("--port", type=int, default=0)
    args.add_argument("--parent", type=int)
    options = args.parse_args()
    os.umask(0o077)
    data = options.data.resolve()
    home = data / "evaluation"
    home.mkdir(parents=True, exist_ok=True)
    lock = (home / "service.lock").open("a")
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    vault = home / "vault"
    if not vault.exists():
        with tempfile.TemporaryDirectory(dir=home) as tmp:
            seed = Path(tmp) / "vault"
            shutil.copytree(
                ROOT / "xhs-knowledge",
                seed,
                ignore=shutil.ignore_patterns(".agents", ".vendor"),
            )
            os.rename(seed, vault)
    os.environ["DARWIN_XHS_WIKI"] = str(vault)
    os.environ.setdefault("DARWIN_CODEX", os.environ.get("TUXU_CODEX_BIN", "codex"))
    sys.path.insert(0, str(ROOT / "darwin-console"))
    import attribution
    import runner
    import studio
    import studio_bridge
    import versions
    import production_configs
    from common import filelock, need, read, save

    sys.path.append(str(HOST / "server"))
    import stage_settings
    from server import App, Handler

    origin = f"http://127.0.0.1:{options.workbench_port}"
    allowed = {origin, origin.replace("127.0.0.1", "localhost")}
    workspace = dict(project=str(HOST), workspace=str(data), origin=origin)

    class WorkbenchApp(App):
        def register_workbench(self):
            catalog = versions.ensure_catalog(self.runs)
            manifest=self.runs/".versions/workbench-skills.json"
            shipped=read(manifest,{})
            for name in ("tuxu-produce-content", stage_settings.SELECTION_SKILL, "tuxu-render-note", stage_settings.TEMPLATE_SKILL):
                note = "工作台原生 Skill · " + name
                prior = shipped.get(name) or next(
                    (r["id"] for r in reversed(catalog["skills"]) if r["note"] == note),
                    None,
                )
                key = versions.register_skill(
                    self.runs, HOST / ".agents/skills" / name, prior, None, note
                )
                shipped[name]=key
                if name == stage_settings.SELECTION_SKILL:
                    self.builtin_selector=key
                    continue
                if name == "tuxu-produce-content":
                    self.builtin_orchestrator=key
                    continue
            save(manifest,shipped)

        def handles_versions(self):
            conn = http.client.HTTPConnection(
                "127.0.0.1", options.workbench_port, timeout=2
            )
            try:
                conn.request("GET", "/api/workspace/config-capabilities")
                response = conn.getresponse()
                return (
                    response.status == 200
                    and json.loads(response.read()).get("stageVersions") is True
                )
            except (ValueError, OSError, http.client.HTTPException):
                return False
            finally:
                conn.close()

        def dispatch(self, method, path, body=None):
            if method == "GET" and path == "/api/workbench":
                return workspace
            parts = urlsplit(path).path.strip("/").split("/")
            if parts==["api","orchestration-skill"] and method=="GET":
                return {"builtin":self.builtin_orchestrator}
            if parts==["api","selection-skill"] and method=="GET":
                return {"active":stage_settings.active_id(data,"selection"),"builtin":self.builtin_selector}
            if parts==["api","selection-skill","activate"] and method=="POST":
                need(isinstance(body,dict) and "id" in body and "expected" in body,"请提供要启用的选模版本")
                key=body["id"]
                if key is not None:stage_settings.archived_skill(data,key,stage_settings.SELECTION_SKILL)
                with filelock(home/"activation.lock"):
                    state=read(home/"active.json",{})
                    need(state.get("selection") in (body["expected"],key),"选模版本已更新，请刷新",409)
                    state["selection"]=key
                    save(home/"active.json",state)
                return {"active":key,"builtin":self.builtin_selector}
            if parts[:2] == ["api","attribution"]:
                return attribution.api(self,data,method,parts[2:],body or {})
            if (
                len(parts) in (3, 4)
                and parts[:2] == ["api", "system-config"]
                and parts[2] in production_configs.STAGES
            ):
                stage = parts[2]
                if len(parts) == 3 and method == "GET":
                    result = super().dispatch(method, path, body)
                    eligible = []
                    for row in result["versions"]:
                        try:
                            stage_settings.binding(data, stage, row["id"])
                            eligible.append(row["id"])
                        except ValueError:
                            pass
                    return dict(
                        result,
                        production=dict(
                            active=stage_settings.active_id(data, stage),
                            eligible=eligible,
                            connected=self.handles_versions(),
                        ),
                    )
                if parts[3:] == ["activate"] and method == "POST":
                    need(
                        self.handles_versions(), "当前工作台主进程尚未加载版本配置", 409
                    )
                    need(
                        isinstance(body, dict) and "expected" in body and "id" in body,
                        "请提供当前和目标版本",
                    )
                    key = body["id"]
                    if key is not None:
                        need(isinstance(key, str) and key, "生产版本无效")
                        stage_settings.binding(data, stage, key)
                    with filelock(home / "activation.lock"):
                        state = read(home / "active.json", {})
                        need(
                            state.get(stage) in (body["expected"], key),
                            "生产版本已更新，请刷新",
                            409,
                        )
                        state[stage] = key
                        save(home / "active.json", state)
                    return dict(active=key)
            return super().dispatch(method, path, body)

        def studio_api(self, get, route, body):
            if route == ["material-case"] and not get:
                key = body.get("material_id")
                need(isinstance(key, str) and 0 < len(key) <= 256, "素材标识无效")
                return studio.material_case(self.runs, data, key)
            if (
                len(route) == 3
                and route[0] == "batches"
                and route[2] == "deliver"
                and not get
            ):
                batch = studio.directory(self.runs, route[1])
                need(
                    not read(batch / "snapshot.json")["sample"],
                    "验收样本不能写入生产会话",
                    409,
                )
                return studio_bridge.deliver(batch, studio_bridge.service(origin))
            if get and len(route) == 2 and route[0] == "record":
                for path in studio.home(self.runs).glob("batches/*/receipts.json"):
                    if read(path).get("compose", {}).get("recordId") == route[1]:
                        return dict(batch_id=path.parent.name)
                return dict(batch_id=None)
            return super().studio_api(get, route, body)

    class WorkbenchHandler(Handler):
        def valid_origin(self, value, host):
            return value in allowed or super().valid_origin(value, host)

        def end_headers(self):
            caller = self.headers.get("Origin")
            if caller in allowed:
                self.send_header("Access-Control-Allow-Origin", caller)
                self.send_header("Vary", "Origin")
            super().end_headers()

        def do_OPTIONS(self):
            if self.headers.get("Origin") not in allowed or self.headers.get(
                "Host"
            ) not in {
                f"127.0.0.1:{self.server.server_port}",
                f"localhost:{self.server.server_port}",
            }:
                return self.send_error(403)
            self.send_response(204)
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.end_headers()

    with http.server.ThreadingHTTPServer(
        ("127.0.0.1", options.port), WorkbenchHandler
    ) as service:
        app = WorkbenchApp(home / "runs", seed_production_configs=False)
        service.app = app
        app.register_workbench()
        save(studio.home(app.runs) / "source.json", dict(data=str(data)))
        app.recover()
        attribution.recover(app,data)
        save(home / "endpoint.json", dict(port=service.server_port))
        if options.parent:

            def monitor():
                while os.getppid() == options.parent:
                    threading.Event().wait(2)
                service.shutdown()

            threading.Thread(target=monitor, daemon=True).start()
        signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
        print(f"图序评测与知识服务 127.0.0.1:{service.server_port}", flush=True)
        try:
            service.serve_forever()
        finally:
            runner.stop_processes()
            (home / "endpoint.json").unlink(missing_ok=True)


if __name__ == "__main__":
    main()
