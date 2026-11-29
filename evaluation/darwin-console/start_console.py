import argparse
import http.server
from html.parser import HTMLParser
import signal
import urllib.request
from server import App, Handler
from common import *
import runner


class Assets(HTMLParser):
    def __init__(self):
        super().__init__()
        self.files = []

    def handle_starttag(self, tag, attrs):
        d = dict(attrs)
        if tag == "script" and d.get("src"):
            self.files.append(d["src"])
        if (
            tag == "link"
            and d.get("href")
            and d.get("rel") in ("stylesheet", "modulepreload")
        ):
            self.files.append(d["href"])


def dist_ready(front):
    index = front / "dist/index.html"
    if not index.is_file():
        return False
    doc = Assets()
    doc.feed(index.read_text())
    return bool(doc.files) and all(
        (index.parent / p.lstrip("/")).is_file() for p in doc.files
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--data-dir", type=Path, default=CONSOLE / "runs")
    args = parser.parse_args()
    runs = args.data_dir.resolve()
    url = f"http://127.0.0.1:{args.port}"
    try:
        with urllib.request.urlopen(url + "/api/instance", timeout=1) as response:
            info = json.load(response)
        if info.get("project_root") == str(ROOT) and info.get("data_dir") == str(runs):
            print(url, flush=True)
            return
        raise SystemExit("端口已占用，请通过 --port 选择其他端口")
    except (OSError, ValueError):
        pass
    front = CONSOLE / "frontend"
    if not dist_ready(front):
        if not (front / "node_modules").exists():
            subprocess.run(["npm", "ci"], cwd=front, check=True)
        subprocess.run(["npm", "run", "build"], cwd=front, check=True)
        need(dist_ready(front), "构建产物不完整")
    runs.mkdir(parents=True, exist_ok=True)
    with (runs / ".server.lock").open("a+") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("该评测数据目录已有服务管理")
        try:
            httpd = http.server.ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
        except OSError as exc:
            raise SystemExit(f"无法监听 {url}（{exc}）；端口占用时可用 --port 更换端口")
        with httpd:
            httpd.app = App(runs)
            httpd.app.recover()
            signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
            print(url + "/", flush=True)
            try:
                httpd.serve_forever()
            finally:
                runner.stop_processes()


if __name__ == "__main__":
    main()
