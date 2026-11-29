"""Isolated acceptance tests. Every model response and simulated image here is a test fixture."""

from pathlib import Path
import contextlib
import io
import json
import os
import shutil
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch
import zlib

CONSOLE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CONSOLE))
import case_inputs
import evolution
import experiments
import feedback
import knowledge_workflow as kw
import runner
import server
import versions
import xhs_wiki as wiki
from common import Problem, ROOT, KNOWLEDGE, VAULT, TOOLS, py, read, save, sha, uid
from start_console import dist_ready


def fixture_image(n):
    def chunk(tag, data):
        return (
            struct.pack(">I", len(data))
            + tag
            + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
        )

    row = b"".join(
        bytes(((i + n * 37) % 256, (n * 13) % 256, i % 211)) for i in range(320)
    )
    pixels = (b"\0" + row) * 320
    header = struct.pack(">IIBBBBB", 320, 320, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(pixels))
        + chunk(b"IEND", b"")
    )


class Acceptance(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        tmp = Path(self.temp.name).resolve()
        self.vault = tmp / "vault"
        init = [
            TOOLS / "claude-obsidian.py",
            "init",
            self.vault,
            "--operation-id",
            "init-test",
            "--generated-at",
            "2026-11-28T00:00:00Z",
        ]
        approval = json.loads(py(*init))["approved_plan_sha256"]
        py(*init, "--approved-plan-sha256", approval, "--apply")
        for rel in (
            "workflows/xhs-extract-update.md",
            "wiki/xhs/cover/cover-object.md",
            "xhs-sources.json",
        ):
            target = self.vault / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / "xhs-knowledge" / rel, target)
        (self.vault / "wiki/xhs/xhs-playbook.md").write_text(
            "# 合成测试\n<!-- xhs-console:notes:start -->\n<!-- xhs-console:notes:end -->\n"
        )
        self.home = tmp / "test-origins"
        self.env = patch.dict(os.environ, {"CODEX_HOME": str(self.home)})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.runs = tmp / "runs"
        self.runs.mkdir()
        catalog = versions.ensure_catalog(self.runs)
        self.assertEqual((len(catalog["skills"]), len(catalog["judges"])), (1, 1))
        k = versions.register_skill(
            self.runs, KNOWLEDGE, catalog["default_skill"], None, "合成测试知识版"
        )
        self.sel = dict(
            case_id="desk-demo",
            skill_a=catalog["default_skill"],
            skill_b=k,
            judge_version=catalog["default_judge"],
        )
        self.app = server.App(self.runs)
        self.schedule = patch.object(
            self.app, "schedule"
        )  # Test schedules intentionally drained by the test.
        self.schedule.start()
        self.addCleanup(self.schedule.stop)

    def test_production_configuration_versions_and_blind_targets(self):
        api = self.app.dispatch
        template_path = "/api/system-config/template"
        content_path = "/api/system-config/content"
        (template,) = api("GET", template_path)["versions"]
        baseline, knowledge = api("GET", content_path)["versions"]
        changed = dict(
            template["config"],
            instructions="合成测试的模板拆层要求",
            parent=template["id"],
            note="测试指令修订",
        )
        revised = api("POST", template_path, changed)
        self.assertEqual(revised, api("POST", template_path, changed))
        self.assertEqual(template, api("GET", template_path)["versions"][0])
        with self.assertRaises(Problem):
            api("POST", template_path, dict(changed, parent=baseline["id"]))
        self.assertEqual(api("GET", content_path)["versions"], [baseline, knowledge])
        candidate = api(
            "POST",
            content_path,
            dict(
                baseline["config"],
                model="test-model",
                parent=baseline["id"],
                note="合成模型参数测试",
            ),
        )
        request = dict(
            case_id="desk-demo",
            judge_version=self.sel["judge_version"],
            config_a=baseline["id"],
            config_b=candidate["id"],
            client_request_id=uid(),
        )
        other = api(
            "POST",
            content_path,
            dict(
                candidate["config"],
                provider="jev",
                parent=candidate["id"],
                note="合成待接入服务",
            ),
        )
        for invalid in (template["id"], baseline["id"], other["id"]):
            with self.assertRaises(Problem):
                api("POST", "/api/runs", dict(request, config_b=invalid))
        status, created = api("POST", "/api/runs", request)
        self.assertEqual(status, 202)
        self.assertEqual(created, api("POST", "/api/runs", request)[1])
        run = self.runs / created["id"]
        pair = read(run / "private/production-configs.json")
        self.assertEqual(pair, dict(a=baseline, b=candidate))
        self.assertNotIn("production_configs", experiments.detail(run))
        # Capture the real adapter's argv, stopping before a model is invoked.
        for side, path, model_id in (
            ("x", "previous", None),
            ("s0", "snapshot", "test-model"),
        ):
            with patch.object(
                runner.subprocess, "Popen", side_effect=RuntimeError("fixture stop")
            ) as launch:
                with self.assertRaisesRegex(RuntimeError, "fixture stop"):
                    runner.create_arm(run, side, run / "private" / path)
                argv = launch.call_args.args[0]
                self.assertEqual(
                    argv[argv.index("--model") + 1] if "--model" in argv else None,
                    model_id,
                )
        self.make_arms(run)
        feedback.review(
            run, dict(pages=["A", "B", "none"], copy="A", reason="合成验收理由"), True
        )
        with patch.object(runner, "model", side_effect=self.ballot), patch.object(
            feedback, "prepare"
        ):
            experiments.adjudicate(run)
        result = experiments.detail(run)
        key = read(run / "private/keys/lift.json")["j1"]["dev-1"]
        self.assertEqual(
            result["production_configs"], {k: pair[v] for k, v in key.items()}
        )
        self.assertEqual(api("GET", "/api/knowledge/review-sources")[0]["id"], run.name)
        text = versions.content(self.runs, "skills", self.sel["skill_a"])
        proposal = dict(
            action="skill",
            hypothesis="合成候选",
            evidence="合成记录",
            expected_effect="测试",
            before=text,
            after=text + "\n合成候选说明。\n",
        )
        plan = feedback.build_plan(run, proposal, "b", "合成基线")
        next_selection = plan["selection"]
        self.assertEqual(next_selection["config_a"], candidate["id"])
        self.assertEqual(
            api("GET", content_path)["versions"][-1]["config"],
            dict(candidate["config"], skill_id=next_selection["skill_b"]),
        )
        child = experiments.create(self.runs, next_selection, parent=run, keep="s0")
        self.assertEqual(
            read(child / "private/production-configs.json")["a"], candidate
        )
        self.assertEqual(read(run / "private/production-configs.json"), pair)

    def run_fixture(self):
        with patch.object(experiments, "VAULT", self.vault), patch.object(
            wiki,
            "snapshot",
            side_effect=lambda dest, ref: self.snap(dest, ref, vault=self.vault),
        ):
            return experiments.create(self.runs, self.sel)

    snap = staticmethod(wiki.snapshot)

    def make_arms(self, run):
        for i, side in enumerate(("x", "s0")):
            log = run / "private/executions" / side
            work = log / "synthetic-work"
            sub = work / "submission"
            publish = sub / "发布"
            publish.mkdir(parents=True)
            for name in [
                "发布/标题.txt",
                "发布/正文.txt",
                "创作依据.md",
                "answer.md",
                "transcript.md",
            ]:
                (sub / name).write_text("合成测试记录 " + str(i))
            thread = uid()
            originals = self.home / "generated_images" / thread
            originals.mkdir(parents=True)
            (log / "events.jsonl").write_text(
                json.dumps({"type": "thread.started", "thread_id": thread}) + "\n"
            )
            for n in range(2 + i):
                raw = fixture_image(i * 4 + n)
                (originals / ("call_test" + str(n) + ".png")).write_bytes(raw)
                (publish / f"{n+1:02}.png").write_bytes(raw)
            target = run / "private/runs" / side / "dev-1"
            runner.validate(work, log, run / "private/source", target)
            self.assertEqual(len(read(log / "provenance.json")["pages"]), 2 + i)
        runner.publish(run)

    @staticmethod
    def ballot(work, log, prompt, images, schema, **options):
        has = {s: sum(p.name.startswith(s + "-") for p in images) for s in "AB"}
        n = max(has.values())
        item = lambda pref: dict(prefer=pref, reason="合成选票：测量对象清楚。")
        return dict(
            test="dev-1",
            prefer="A",
            margin="slight",
            reason="测试整体理由",
            short_reason="测试理由",
            fact_claim="",
            A_checks_passed=5,
            B_checks_passed=4,
            item_votes=dict(
                pages=[item("A" if i < has["A"] else "B") for i in range(n)],
                copy=item("B"),
            ),
        )

    def test_cold_start_assets_cases_versions_and_http(self):
        app = self.app
        self.assertTrue(dist_ready(CONSOLE / "frontend"))
        info = app.dispatch("GET", "/api/instance")
        self.assertEqual(info["project_root"], str(ROOT))
        self.assertEqual(info["data_dir"], str(self.runs))
        for c in app.dispatch("GET", "/api/state")["cases"]:
            for i in range(c["pages"]):
                raw, mime = app.dispatch(
                    "GET", f"/api/cases/{c['id']}/references/{i+1}"
                )
                self.assertGreater(len(raw), 512)
        self.assertEqual(len(app.dispatch("GET", "/api/versions")["skills"]), 2)

        class Stream:
            def __init__(self, packet):
                self.r = io.BytesIO(packet)
                self.w = io.BytesIO()

            def makefile(self, mode, *args):
                return self.r

            def sendall(self, data):
                self.w.write(data)

        from types import SimpleNamespace

        def request(packet):
            stream = Stream(packet.encode())
            server.Handler(
                stream,
                ("127.0.0.1", 0),
                SimpleNamespace(app=app, server_address=("127.0.0.1", 8765)),
            )
            return stream.w.getvalue().split(b"\r\n", 1)[0]

        self.assertIn(
            b"200", request("GET /api/state HTTP/1.1\r\nHost: 127.0.0.1:8765\r\n\r\n")
        )
        self.assertIn(
            b"403", request("GET /api/state HTTP/1.1\r\nHost: other.example\r\n\r\n")
        )
        self.assertIn(
            b"403",
            request(
                "POST /api/runs HTTP/1.1\r\nHost: 127.0.0.1:8765\r\nOrigin: https://other.example\r\n\r\n"
            ),
        )
        self.assertIn(
            b"415",
            request(
                "POST /api/runs HTTP/1.1\r\nHost: 127.0.0.1:8765\r\nContent-Type: text/plain\r\n\r\n"
            ),
        )
        self.assertIn(
            b"404",
            request(
                "GET /private/keys/lift.json HTTP/1.1\r\nHost: 127.0.0.1:8765\r\n\r\n"
            ),
        )

    def test_blinding_retry_feedback_and_idempotent_child(self):
        run = self.run_fixture()
        self.make_arms(run)
        detail = experiments.detail(run)
        self.assertFalse(
            {"identities", "verdict", "optimization", "rationales"} & detail.keys()
        )
        for side in "AB":
            self.assertEqual(
                set(detail["bundle"]["sides"][side]), {"title", "body", "images"}
            )
        sides = detail["bundle"]["sides"]
        short = next(s for s in "AB" if len(sides[s]["images"]) == 2)
        draft = {"pages": ["A", None, None], "copy": "B", "reason": ""}
        feedback.review(run, draft, False)
        self.assertEqual(experiments.detail(run)["review"]["pages"], draft["pages"])
        bad = dict(draft, pages=["A", "B", short], reason="合成运营理由")
        with self.assertRaises(Problem):
            feedback.review(run, bad, True)
        vote = dict(bad, pages=["A", "B", "none"])
        feedback.review(run, vote, True)
        self.assertEqual(
            feedback.review(run, dict(vote, reason="覆盖"), True)["reason"],
            vote["reason"],
        )
        self.assertIsNone(read(run / "feedback-request.json")["next_run_id"])
        with self.assertRaises(Problem):
            feedback.confirm(run)
        fingerprints = lambda: {
            p.relative_to(run).as_posix(): sha(p.read_bytes())
            for p in (run / "public").rglob("*")
            if p.is_file()
        }
        before = fingerprints()
        calls = []

        def interrupted(*args, **kwargs):
            calls.append(str(args[1]))
            if len(calls) == 2:
                raise RuntimeError("模拟阅卷中断")
            return self.ballot(*args, **kwargs)

        with patch.object(runner, "model", side_effect=interrupted):
            experiments.adjudicate(run)
        self.assertEqual(read(run / "state.json")["stage"], "judge_failed")
        self.assertTrue((run / "private/assessments/lift/votes/j1.json").exists())
        self.assertEqual(
            self.app.dispatch("POST", "/api/runs/" + run.name + "/judge-retry", {})[0],
            202,
        )
        with patch.object(
            runner, "model", side_effect=self.ballot
        ) as model, patch.object(feedback, "prepare"):
            experiments.adjudicate(run)
            self.assertEqual(model.call_count, 2)
        self.assertEqual(before, fingerprints())
        old = read(run / "verdict.json")
        self.assertEqual(len(old["ballots"]), 3)
        for v in old["ballots"]:
            self.assertEqual(
                v["pages"][0]["prefer"],
                v["mapping"][v["raw"]["item_votes"]["pages"][0]["prefer"]],
            )
        self.assertIn("裁决", old["tally"])
        side, why = feedback.base_side(run)
        baseline = self.sel["skill_" + side]
        source = versions.content(self.runs, "skills", baseline)
        anchor = "先用一句话写下每页要回答的问题。"
        self.assertIn(anchor, source)
        proposal = dict(
            action="both",
            hypothesis="测试假设",
            evidence="测试中可见尺子的起点",
            expected_effect="对象更清楚",
            before=anchor,
            after=anchor + "标注尺子的起点。",
            judge_rule="两侧都核对尺子的起点。",
            judge_evidence="测试图中的刻度可见",
            explanation="隔离测试",
        )
        with patch.object(runner, "model", side_effect=self.ballot):
            plan = feedback.build_plan(run, proposal, side, why)
        self.assertTrue(plan["skill_diff"] and plan["judge_diff"])
        self.assertEqual(before, fingerprints())
        save(run / "optimization/prepared/feedback.json", plan)
        save(run / "feedback-request.json", dict(status="ready", next_run_id=None))
        from concurrent.futures import ThreadPoolExecutor

        with ThreadPoolExecutor(2) as pool:
            children = list(pool.map(lambda _: feedback.confirm(run), [0, 1]))
        child = children[0]
        self.assertEqual(child, children[1])
        self.assertEqual(len(list(self.runs.glob("*/state.json"))), 2)

        def tree(root):
            return {
                p.relative_to(root): sha(p.read_bytes())
                for p in root.rglob("*")
                if p.is_file()
            }

        for folder in ["source", "knowledge"]:
            self.assertEqual(
                tree(run / "private" / folder), tree(child / "private" / folder)
            )
        self.assertEqual(read(child / "private/selection.json"), plan["selection"])
        self.assertTrue((child / "private/runs/x/dev-1").exists())
        self.assertFalse((child / "private/runs/s0/dev-1").exists())

    def test_knowledge_publication_and_frozen_recall(self):
        ref = case_inputs.CASES / "desk-demo/reference.json"
        base = self.runs / "old"
        old = wiki.snapshot(base, ref, vault=self.vault)
        self.assertEqual(old["matches"]["cover"][0]["id"], "cover-object")
        before = (base / "recall.json").read_bytes()
        material = "先确认抽屉的可用深度。\n尺子的起点需要贴住前沿。"
        job = kw.begin(
            dict(
                source_title="合成运营试读", locator="本测试第 2 行", material=material
            ),
            self.vault,
        )
        item = dict(
            id="measure-start",
            stage="inner",
            action="create",
            tags=["内页", "步骤"],
            title="抽屉测量的起点",
            quote="尺子的起点需要贴住前沿。",
            reason="测量可复现",
            scope="抽屉测量",
            before="",
            after="内页示范步骤：尺子的起点需要贴住前沿。",
        )
        with self.assertRaises(Problem):
            kw.ready(job, [dict(item, quote="原文没有这句话")])
        ready = kw.ready(job, [item])
        self.assertEqual(ready["proposals"][0]["line"], 2)
        with self.assertRaises(Problem):
            kw.apply_job(
                job, dict(revision="stale", selected_ids=[item["id"]]), self.vault
            )
        body = dict(revision=ready["revision"], selected_ids=[item["id"]])
        self.assertEqual(kw.apply_job(job, body, self.vault)["status"], "applied")
        self.assertEqual(kw.apply_job(job, body, self.vault)["status"], "applied")
        fresh = wiki.snapshot(self.runs / "new", ref, vault=self.vault)
        self.assertEqual(before, (base / "recall.json").read_bytes())
        self.assertNotEqual(fresh["snapshot"], old["snapshot"])
        self.assertEqual(fresh["matches"]["inner"][0]["id"], item["id"])
        graph = wiki.structure(self.vault)
        self.assertIn(
            dict(source=item["id"], target=ready["source"]["id"], kind="出处"),
            graph["edges"],
        )

    def test_catalog_revision_and_source_trace(self):
        card = next(
            n for n in wiki.structure(self.vault)["nodes"] if n["id"] == "cover-object"
        )
        body = dict(
            id=card["id"],
            revision=card["revision"],
            source_title="合成投放审核",
            source_type="ad_report",
            locator="测试表!B2",
            placement_id="合成投放",
            window="合成窗口",
            impressions=100,
            clicks=2,
            material="合成记录：缩略图中的尺子可见。",
            quote="尺子可见",
            reason="记录细节",
            scope="合成收纳图",
            after="只在单个测试素材的缩略封面核对尺子的位置。",
        )
        with self.assertRaises(Problem):
            kw.propose_edit(dict(body, clicks=-1), self.vault)
        with self.assertRaises(Problem):
            kw.propose_edit(dict(body, quote="原文中不存在"), self.vault)
        first = kw.propose_edit(body, self.vault)
        other = kw.propose_edit(dict(body, after="并行修订"), self.vault)
        self.assertEqual(
            wiki.parse_card(self.vault / "wiki/xhs/cover/cover-object.md")["body"],
            card["body"],
        )
        kw.apply_job(
            kw.job_path(first["id"], self.vault),
            dict(revision=first["revision"], selected_ids=[card["id"]]),
            self.vault,
        )
        with self.assertRaises(Problem) as conflict:
            kw.apply_job(
                kw.job_path(other["id"], self.vault),
                dict(revision=other["revision"], selected_ids=[card["id"]]),
                self.vault,
            )
        self.assertEqual(conflict.exception.status, 409)
        graph = wiki.structure(self.vault)
        source = next(n for n in graph["nodes"] if n["id"] == first["source"]["id"])
        self.assertEqual(
            (source["clicks"], source["impressions"], source["locator"]),
            (2, 100, "测试表!B2"),
        )
        self.assertIn(
            dict(source="xhs-playbook", target=card["id"], kind="导航"), graph["edges"]
        )
        self.assertIn(
            dict(source=card["id"], target=source["id"], kind="出处"), graph["edges"]
        )
        run = self.run_fixture()
        self.make_arms(run)
        bundle = read(run / "bundle.json")
        for side in bundle["sides"].values():
            side["rationale"] = "合成记录：cover-object 对应封面主体"
        save(run / "bundle.json", bundle)
        save(run / "verdict.json", {})
        self.assertEqual(experiments.knowledge_usage(self.runs, source), [])
        save(run / "review.json", dict(submitted=True))
        trace = experiments.knowledge_usage(self.runs, source)
        self.assertEqual(len(trace), 1)
        self.assertEqual(trace[0]["skill_id"], self.sel["skill_b"])
        self.assertEqual(trace[0]["citation"], "合成记录：cover-object 对应封面主体")
        self.assertEqual(
            trace[0]["snapshot"],
            read(run / "private/knowledge/recall.json")["snapshot"],
        )

    def test_provenance_rejects_wrong_thread_and_links(self):
        run = self.run_fixture()
        self.make_arms(run)
        log = run / "private/executions/x"
        work = log / "synthetic-work"
        folder = work / "submission/发布"
        second = folder / "02.png"
        payload = dict(
            title="合成标题",
            body="合成正文",
            rationale="合成依据",
            answer="合成说明",
            transcript="合成过程",
            image_order=[2, 1],
        )
        with self.assertRaises(Problem):
            runner.write_submission(
                run / "invalid-delivery", log, dict(payload, image_order=[1, 7])
            )
        delivery = run / "typed-delivery"
        runner.write_submission(delivery, log, payload)
        runner.validate(delivery, log, run / "private/source", run / "typed-accepted")
        self.assertEqual(
            (run / "typed-accepted/发布/01.png").read_bytes(), second.read_bytes()
        )
        for data in [
            fixture_image(55),
            (folder / "01.png").read_bytes(),
            next((run / "private/source").glob("ref-*")).read_bytes(),
        ]:
            second.write_bytes(data)
            with self.assertRaises(Problem):
                runner.validate(work, log, run / "private/source", run / "reject")
            self.assertFalse((run / "reject").exists())
        second.unlink()
        second.symlink_to(folder / "01.png")
        with self.assertRaises(Problem):
            runner.validate(work, log, run / "private/source", run / "reject")


if __name__ == "__main__":
    unittest.main(verbosity=2)
