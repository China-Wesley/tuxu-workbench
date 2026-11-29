import http.server
import mimetypes
from urllib.parse import parse_qs, unquote, urlsplit
import production_configs
import case_inputs
import studio
import brief_review
import experiments
import evolution
import feedback
import knowledge_workflow as workflow
import runner
import versions
import xhs_wiki as wiki
from common import *


class File:
    def __init__(self, path, mime=None):
        self.path = path
        self.mime = (
            mime or mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        )


class App:
    def __init__(self, runs, dist=None, *, seed_production_configs=True):
        self.runs = runs.resolve()
        self.dist = (dist or CONSOLE / "frontend/dist").resolve()
        self.running = set()
        self.runs.mkdir(parents=True, exist_ok=True)
        catalog = versions.ensure_catalog(self.runs)
        knowledge_skill = versions.register_skill(
            self.runs,
            KNOWLEDGE,
            catalog["default_skill"],
            None,
            "加入已发布知识的分环节召回",
        )

        if seed_production_configs:
            production_configs.initialize(self.runs, catalog["default_skill"], knowledge_skill)

    def schedule(self, key, func, *args):
        with LOCK:
            if key in self.running:
                return
            self.running.add(key)

        def work():
            try:
                func(*args)
            finally:
                with LOCK:
                    self.running.discard(key)

        threading.Thread(target=work, daemon=True).start()

    def recover(self):
        for p in self.runs.glob("*/state.json"):
            run = p.parent
            st = read(p)["stage"]
            if st in ("generating", "judging"):
                experiments.state(
                    run,
                    stage=(
                        "judge_interrupted"
                        if (run / "bundle.json").exists()
                        else "generation_interrupted"
                    ),
                )
            elif st == "queued":
                self.schedule((run.name, "generate"), experiments.generate, run)
            req = read(run / "feedback-request.json", {})
            if not req and read(run / "review.json", {}).get("submitted"):
                req = dict(
                    status="queued",
                    next_run_id=None,
                    reason=read(run / "review.json")["reason"],
                )
                save(run / "feedback-request.json", req)
            if req.get("status") == "confirming":
                child = feedback.confirm(run)
                if read(child / "state.json")["stage"] == "queued":
                    self.schedule((child.name, "generate"), experiments.generate, child)
            if req.get("status") in ("running", "queued"):
                save(run / "feedback-request.json", dict(req, status="queued"))
                self.schedule((run.name, "feedback"), feedback.prepare, run)
        for p in studio.home(self.runs).glob("batches/*/*-state.json"):
            if read(p).get("status") == "running":
                save(p, dict(status="interrupted"))
        for p in workflow.jobs().glob("*/job.json"):
            job = read(p)
            if job["status"] in ("running", "queued"):
                self.schedule((p.parent.name, "extract"), workflow.extract, p.parent)

    def dispatch(self, method, path, body=None):
        url = urlsplit(path)
        q = parse_qs(url.query)
        parts = unquote(url.path).strip("/").split("/")
        need(
            not any(x in (".", "..") or "\\" in x or "\0" in x for x in parts),
            "无效路径",
            404,
        )
        get = method == "GET"
        body = body or {}
        if parts[0] != "api":
            need(get, "仅支持 GET", 405)
            static = self.dist / ("/".join(parts) or "index.html")
            need(
                static.is_file() and static.resolve().is_relative_to(self.dist),
                "页面不存在",
                404,
            )
            return File(static)
        route = parts[1:]
        if get and route == ["instance"]:
            return dict(
                application="xhs-eval-console",
                project_root=str(ROOT),
                data_dir=str(self.runs),
            )
        if get and route == ["state"]:
            runs = sorted(
                [experiments.brief(p.parent) for p in self.runs.glob("*/state.json")],
                key=lambda x: x["created"],
                reverse=True,
            )
            return dict(
                cases=case_inputs.cases(self.runs),
                runs=runs,
                active_id=next(
                    (
                        r["id"]
                        for r in runs
                        if r["stage"] in ("queued", "generating", "judging")
                    ),
                    None,
                ),
            )
        if get and route[:1] == ["cases"] and len(route) >= 2:
            folder = case_inputs.folder_for(route[1], self.runs)
            need((folder / "reference.json").is_file(), "用例不存在", 404)
            if len(route) == 2:
                return read(folder / "reference.json")
            if len(route) == 4 and route[2] == "references":
                images = case_inputs.files(folder)
                i = self.page(route[3], len(images))
                ext, raw = images[i]
                return (raw, "image/png" if ext == "png" else "image/jpeg")
        if route[:1] == ["studio"]:
            return self.studio_api(get, route[1:], body)
        if route[:1] == ["system-config"] and len(route) == 2:
            if get:
                return dict(versions=production_configs.records(self.runs, route[1]))
            return production_configs.register(self.runs, route[1], body)
        if route[:1] == ["versions"]:
            return self.version_api(get, route[1:], body)
        if route[:1] == ["knowledge"]:
            return self.knowledge_api(get, route[1:], body, q)
        if route == ["runs"] and not get:
            with LOCK:
                selection = dict(body)
                key = selection.pop("client_request_id", None)
                if key is not None:
                    need(
                        isinstance(key, str) and re.fullmatch("[a-f0-9]{32}", key),
                        "发起请求标识无效",
                    )
                selection, _ = production_configs.resolve(self.runs, selection)
                if key and (self.runs / key).exists():
                    p = experiments.run_path(self.runs, key)
                    need(
                        read(p / "private/selection.json") == selection,
                        "该请求已经使用另一配置",
                        409,
                    )
                else:
                    p = experiments.create(self.runs, selection, fixed_id=key)
                if read(p / "state.json")["stage"] == "queued":
                    self.schedule((p.name, "generate"), experiments.generate, p)
            return 202, dict(id=p.name)
        if route[:1] == ["runs"] and len(route) >= 2:
            return self.run_api(
                get, experiments.run_path(self.runs, route[1]), route[2:], body
            )
        raise Problem("接口不存在", 404)

    def studio_api(self, get, route, body):
        base = studio.home(self.runs)
        config = read(base / "source.json", {})
        if get and route == ["batches"]:
            captures = [
                studio.summary(x.parent) for x in base.glob("batches/*/snapshot.json")
            ]
            return dict(
                batches=sorted(captures, key=lambda x: x["created"], reverse=True),
                connected=bool(config),
            )
        if get and route == ["source"]:
            return dict(draws=studio.latest(Path(config["data"])) if config else [])
        if not get and route == ["imports"]:
            need(config, "尚未连接创作库", 409)
            draw_id = ident(body.get("draw_id"))
            parent = None
            for receipt in base.glob("batches/*/receipts.json"):
                if read(receipt).get("draw", {}).get("drawId") == draw_id:
                    parent = receipt.parent
                    break
            p = studio.capture(self.runs, Path(config["data"]), draw_id, parent=parent)
            return dict(id=p.name)
        need(len(route) >= 2 and route[0] == "batches", "接口不存在", 404)
        p = studio.directory(self.runs, route[1])
        op = route[2:]
        if op[:1] == ["trial"]:
            trial = p / "brief-trial"
            if get and op == ["trial"]:
                return brief_review.blind(trial)
            if get and len(op) == 4 and op[1] == "assets":
                card = brief_review.public_card(
                    trial, read(trial / "frozen.json"), op[2], op[3]
                )
                return File(card / "cover.png")
            if get and op == ["trial", "results"]:
                result = read(trial / "report.json")
                need(result, "独立盲评尚未完成", 409)
                return result
            if not get and op == ["trial", "review"]:
                return brief_review.submit(trial, body)
        if get and not op:
            return studio.detail(p)
        if get and len(op) == 2 and op[0] == "assets":
            keys = read(p / "blind.json")
            need(op[1] in keys, "校样不存在", 404)
            s = read(p / "snapshot.json")
            return File(p / "media" / s["cards"][keys[op[1]]]["image"])
        if get and op == ["handoff"]:
            packet = read(p / "handoff.json")
            need(packet, "请先确认要求", 409)
            return packet
        if not get and op == ["preview-delivery"]:
            config = read(base / "preview-config.json")
            need(
                config and read(p / "snapshot.json")["sample"],
                "仅验收样本可写入验证副本",
                409,
            )
            need((p / "handoff.json").exists(), "请先确认创作要求", 409)
            result = command(
                config["python"],
                "-B",
                CONSOLE / "studio_preview.py",
                "deliver",
                "--runs",
                self.runs,
                "--batch",
                p.name,
            )
            return json.loads(result)
        if not get:
            with LOCK:
                if op in (["draft"], ["review"]):
                    return studio.review(p, body, op == ["review"])
                if op == ["confirm"]:
                    return studio.confirm(p, body)
                if op == ["case"]:
                    return studio.create_case(p, self.runs)
                if op == ["judge"]:
                    st = read(p / "judge-state.json", {}).get("status")
                    if st not in ("running", "ready"):
                        rule = read(p / "judge-rule.json")
                        if not rule:
                            key = (
                                body.get("judge_version")
                                or versions.ensure_catalog(self.runs)["default_judge"]
                            )
                            save(
                                p / "judge-rule.json",
                                dict(
                                    id=key,
                                    rule=versions.content(self.runs, "judges", key),
                                ),
                            )
                        save(p / "judge-state.json", dict(status="running"))
                        self.schedule((p.name, "studio-judge"), studio.judge, p)
                    return 202, dict(id=p.name)
                if op == ["optimize"]:
                    need(
                        read(p / "review.json", {}).get("submitted")
                        and (p / "verdict.json").exists(),
                        "请先提交人工票并完成 AI 评审",
                        409,
                    )
                    need(not (p / "handoff.json").exists(), "下一批要求已经确认", 409)
                    if read(p / "optimization-state.json", {}).get("status") not in (
                        "running",
                        "ready",
                    ):
                        save(p / "optimization-state.json", dict(status="running"))
                        self.schedule((p.name, "studio-optimize"), studio.optimize, p)
                    return 202, dict(id=p.name)
                if op == ["knowledge"]:
                    r = read(p / "review.json", {})
                    need(r.get("submitted"), "请先提交评审", 409)
                    rec = read(p / "knowledge-job.json")
                    if not rec:
                        job = workflow.begin(
                            dict(
                                material=r["reason"],
                                locator="图序评审 " + p.name,
                                source_title="创作采纳理由",
                                source_type="operator_review",
                                batch_id=p.name,
                                draw_id=read(p / "snapshot.json")["drawId"],
                            )
                        )
                        rec = dict(id=job.name)
                        save(p / "knowledge-job.json", rec)
                        self.schedule((job.name, "extract"), workflow.extract, job)
                    return rec
        raise Problem("批次接口不存在", 404)

    @staticmethod
    def page(number, total):
        need(
            number.isascii() and number.isdigit() and 1 <= int(number) <= total,
            "参考页不存在",
            404,
        )
        return int(number) - 1

    def version_api(self, get, route, body):
        catalog = versions.ensure_catalog(self.runs)
        if get and not route:
            return catalog
        need(route and route[0] in ("skills", "judges"), "版本分类无效", 404)
        kind = route[0]
        if get and len(route) == 2:
            key = route[1]
            value = versions.content(self.runs, kind, key)
            rec = next(x for x in catalog[kind] if x["id"] == key)
            previous = (
                versions.content(self.runs, kind, rec["parent"])
                if rec["parent"]
                else ""
            )
            show = lambda x: (
                x
                if isinstance(x, str)
                else json.dumps(x, ensure_ascii=False, indent=2) + "\n"
            )
            return dict(rec, content=value, diff=diff(show(previous), show(value)))
        if not get and len(route) == 1:
            key = versions.revise(
                self.runs,
                kind,
                body.get("parent"),
                body.get("content"),
                text_field(body, "note", 500),
            )
            return dict(id=key)
        raise Problem("版本接口不存在", 404)

    def run_api(self, get, run, route, body):
        if get:
            if not route:
                return experiments.detail(run)
            if len(route) == 3 and route[0] == "assets" and route[1] in ("A", "B"):
                bundle = read(run / "bundle.json", {}).get("sides", {})
                need(
                    route[2] in bundle.get(route[1], {}).get("images", []),
                    "图片不存在",
                    404,
                )
                return File(run / "public" / route[1] / route[2])
            if len(route) == 2 and route[0] == "references":
                files = sorted((run / "private/source").glob("ref-*"))
                return File(files[self.page(route[1], len(files))])
            if route == ["retained-skill"]:
                rec = read(run / "retained.json")
                need(rec, "尚未保留", 409)
                return File(
                    versions.location(self.runs, "skills", rec["version"]) / "SKILL.md",
                    "text/markdown; charset=utf-8",
                )
            if (
                len(route) == 2
                and route[0] == "calibrate"
                and read(run / "review.json", {}).get("submitted")
            ):
                result = read(run / "calibrations" / ident(route[1]) / "state.json")
                need(result, "试评不存在", 404)
                return result
        else:
            with LOCK:
                if route in (["review"], ["feedback"]):
                    submit = route == ["feedback"]
                    result = feedback.review(run, body, submit)
                    if submit:
                        self.schedule((run.name, "feedback"), feedback.prepare, run)
                        req = read(run / "feedback-request.json")
                        return dict(
                            id=run.name,
                            status=req["status"],
                            next_run_id=req["next_run_id"],
                        )
                    return result
                if route == ["judge-retry"]:
                    need(
                        (run / "bundle.json").exists()
                        and read(run / "state.json")["stage"]
                        in ("judge_failed", "judge_interrupted"),
                        "当前任务不支持阅卷重试",
                        409,
                    )
                    self.schedule((run.name, "judge"), experiments.adjudicate, run)
                    return 202, dict(id=run.name)
                if route == ["optimization", "retry"]:
                    need(
                        read(run / "feedback-request.json", {}).get("status")
                        == "failed",
                        "仅失败诊断可重试",
                        409,
                    )
                    self.schedule((run.name, "feedback"), feedback.prepare, run)
                    return 202, dict(id=run.name)
                if route == ["optimization", "confirm"]:
                    child = feedback.confirm(run, body.get("confirmation_note", ""))
                    if read(child / "state.json")["stage"] == "queued":
                        self.schedule(
                            (child.name, "generate"), experiments.generate, child
                        )
                    return 202, dict(id=child.name)
                if route == ["retain"]:
                    return evolution.retain(run, body.get("choice"))
                if route == ["apply"]:
                    return evolution.apply(run)
                if route == ["calibrate"]:
                    folder = evolution.calibrate(run, body)
                    self.schedule(folder.name, evolution.run_calibration, run, folder)
                    return 202, dict(id=folder.name)
                if route == ["activate-rubric"]:
                    return evolution.activate(run, body.get("revision"))
        raise Problem("任务接口不存在", 404)

    def knowledge_api(self, get, route, body, q):
        if get and route == ["review-sources"]:
            rows = []
            for path in self.runs.glob("*/review.json"):
                if read(path).get("submitted"):
                    state = read(path.parent / "state.json")
                    if state:
                        rows.append(
                            dict(
                                id=state["id"],
                                title=state["title"],
                                created=state["created"],
                            )
                        )
            return sorted(rows, key=lambda row: row["created"], reverse=True)
        if get and route in ([], ["structure"], ["document"]):
            with LOCK:
                graph = wiki.structure()
            if route == ["structure"]:
                return graph
            if route == ["document"]:
                key = q.get("id", [""])[0]
                node = next((x for x in graph["nodes"] if x["id"] == key), None)
                need(node, "节点不存在", 404)
                return dict(
                    node,
                    usage=experiments.knowledge_usage(self.runs, node),
                    edges=[
                        e for e in graph["edges"] if key in (e["source"], e["target"])
                    ],
                )
            query = q.get("q", [""])[0].casefold()
            return dict(
                cards=[
                    n
                    for n in graph["nodes"]
                    if n["kind"] == "card"
                    and query in json.dumps(n, ensure_ascii=False).casefold()
                ]
            )
        if route == ["workflow"]:
            fp = VAULT / "workflows/xhs-extract-update.md"
            if not get:
                with LOCK:
                    need(
                        body.get("revision") == sha(fp.read_bytes()), "规则已变化", 409
                    )
                    atomic(fp, text_field(body, "rules").encode())
            recs = [read(p) for p in workflow.jobs().glob("*/job.json")]
            return dict(
                rules=workflow.rules(),
                revision=sha(fp.read_bytes()),
                jobs=[
                    {k: i[k] for k in ("id", "status", "created")}
                    for i in reversed(sorted(recs, key=lambda x: x["created"]))
                ],
            )
        if not get and route == ["workflow", "jobs"]:
            if body.get("feedback_id"):
                r = experiments.run_path(self.runs, body["feedback_id"])
                review = read(r / "review.json", {})
                need(review.get("submitted"), "评审尚未提交", 409)
                body = dict(
                    source_title="运营采纳理由",
                    source_type="operator_review",
                    run_id=r.name,
                    locator=r.name,
                    material=review["reason"],
                )
            job = workflow.begin(body)
            self.schedule(job.name, workflow.extract, job)
            return 202, dict(id=job.name)
        if len(route) >= 3 and route[:2] == ["workflow", "jobs"]:
            p = workflow.job_path(route[2])
            if get and len(route) == 3:
                return read(p / "job.json")
            if not get and route[3:] == ["apply"]:
                return workflow.apply_job(p, body)
        if not get and route == ["proposals"]:
            with LOCK:
                return workflow.propose_edit(body)
        if not get and route == ["draft"]:
            key = ident(body.get("id"))
            with LOCK, filelock(VAULT / ".vault-meta/xhs-console.lock"):
                path = VAULT / "wiki/xhs/drafts" / (key + ".md")
                if path.exists():
                    need(
                        wiki.parse_card(path)["status"] == "draft",
                        "已发布卡须通过修订审核",
                        409,
                    )
                    need(
                        sha(path.read_bytes()) == body.get("revision"),
                        "草稿有新版本",
                        409,
                    )
                else:
                    need(
                        not any(n["id"] == key for n in wiki.structure()["nodes"]),
                        "ID 已使用",
                        409,
                    )
                stage = body.get("stage")
                need(stage in wiki.CARD_STAGES, "未知环节")
                card = dict(
                    id=key,
                    type="concept",
                    publish_to="xhs",
                    status="draft",
                    stage=stage,
                    title=text_field(body, "title", 160),
                    body=text_field(body, "body"),
                    tags=[],
                    evidence=[],
                )
                atomic(path, wiki.serialize(card).encode())
                return dict(id=key, revision=sha(path.read_bytes()))
        raise Problem("知识接口不存在", 404)


class Handler(http.server.BaseHTTPRequestHandler):
    server_version = "XhsConsole/1"

    def valid_origin(self, value, host):
        return value is None or value == "http://" + host

    def process(self):
        try:
            port = self.server.server_address[1]
            host = self.headers.get("Host", "")
            need(host in {f"127.0.0.1:{port}", f"localhost:{port}"}, "Host 无效", 403)
            body = None
            if self.command == "POST":
                origin = self.headers.get("Origin")
                need(self.valid_origin(origin, host), "Origin 无效", 403)
                need(
                    self.headers.get_content_type() == "application/json",
                    "需要 application/json",
                    415,
                )
                n = int(self.headers.get("Content-Length", "0"))
                need(0 < n <= 2_000_000, "请求体大小无效", 413)
                body = json.loads(self.rfile.read(n))
                need(isinstance(body, dict), "需要 JSON 对象")
            result = self.server.app.dispatch(self.command, self.path, body)
            code = 200
            if isinstance(result, tuple) and isinstance(result[0], int):
                code, result = result
            if isinstance(result, File):
                data, mime = result.path.read_bytes(), result.mime
            elif isinstance(result, tuple):
                data, mime = result
            else:
                data, mime = canonical(result), "application/json; charset=utf-8"
        except (Problem, ValueError, KeyError, TypeError) as exc:
            code = getattr(exc, "status", 400)
            data, mime = (
                canonical({"error": str(exc)}),
                "application/json; charset=utf-8",
            )
        except Exception as exc:
            self.log_error("%s", exc)
            code, data, mime = (
                500,
                canonical({"error": "服务执行失败，请查看终端日志"}),
                "application/json; charset=utf-8",
            )
        self.send_response(code)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'none'; object-src 'none'",
        )
        self.end_headers()
        self.wfile.write(data)

    do_GET = process
    do_POST = process
