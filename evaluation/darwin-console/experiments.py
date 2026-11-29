import shutil
import case_inputs
import production_configs
import versions
import xhs_wiki
import runner
from common import *


def run_path(runs, key):
    need(
        isinstance(key, str) and re.fullmatch("[a-f0-9]{32}", key), "无效任务编号", 404
    )
    path = runs / key
    need((path / "state.json").is_file(), "任务不存在", 404)
    return path


def state(run, **changes):
    with LOCK:
        current = read(run / "state.json")
        stage = changes.get("stage")
        if stage and stage != current["stage"]:
            current.setdefault("history", []).append({"stage": stage, "time": now()})
        current.update(changes)
        current["updated"] = now()
        save(run / "state.json", current)
        return current


def create(runs, selection, parent=None, fixed_id=None, keep=None):
    selection, configs = production_configs.resolve(runs, selection)
    a, b, j = (selection.get(k) for k in ("skill_a", "skill_b", "judge_version"))
    need(
        (configs or a != b) and b != "bare",
        "请使用两个不同的创作版本，实验侧须为 Skill",
    )
    paths = [
        None if k == "bare" else versions.location(runs, "skills", k) for k in (a, b)
    ]
    rubric = versions.content(runs, "judges", j)
    key = fixed_id or uid()
    folder = runs / key
    if folder.exists():
        need(
            parent and read(folder / "state.json")["parent"] == parent.name,
            "任务 ID 冲突",
            409,
        )
        return folder
    with tempfile.TemporaryDirectory(dir=runs, prefix=".stage-") as td:
        stage = Path(td) / "job"
        private = stage / "private"
        private.mkdir(parents=True)
        for p, label in zip(paths, ["previous", "snapshot"]):
            if p:
                shutil.copytree(p, private / label)
        shutil.copytree(ROOT / "darwin-skill/references", private / "darwin/references")
        (private / "darwin/scripts").mkdir()
        shutil.copyfile(DARWIN, private / "darwin/scripts/darwin.py")
        if parent:
            shutil.copytree(parent / "private/source", private / "source")
            if (parent / "private/knowledge").is_dir():
                shutil.copytree(parent / "private/knowledge", private / "knowledge")
            ref_hash = sha((private / "source/reference.json").read_bytes())
            if keep:
                shutil.copytree(
                    parent / "private/runs" / keep / "dev-1", private / "runs/x/dev-1"
                )
                old_proof = read(
                    parent / "private/executions" / keep / "provenance.json"
                )
                save(
                    private / "executions/x/provenance.json",
                    dict(old_proof, retained_from=parent.name, original_side=keep),
                )
        else:
            ref_hash = case_inputs.freeze(
                selection["case_id"], private / "source", runs
            )
            if any(p and (p / "scripts/recall_knowledge.py").exists() for p in paths):
                with filelock(VAULT / ".vault-meta/xhs-console.lock"):
                    xhs_wiki.snapshot(
                        private / "knowledge", private / "source/reference.json"
                    )
        # Both anonymous entries use the same evidence packet. Its existence is
        # frozen at creation, so retries never add materials to a past ballot.
        sources = read(private / "knowledge/sources.json", [])
        if sources:
            save(
                private / "assessment-sources.json",
                [
                    {
                        "id": s["id"],
                        "locator": s.get("locator", ""),
                        "excerpt": s.get("material", ""),
                    }
                    for s in sources
                ],
            )
        parent_state = read(parent / "state.json") if parent else {}
        if configs:
            save(private / "production-configs.json", configs)
        save(private / "selection.json", selection)
        save(private / "rubric.json", rubric)
        case_id = selection["case_id"]
        save(
            stage / "state.json",
            dict(
                id=key,
                parent=parent.name if parent else None,
                round=parent_state.get("round", 0) + 1,
                case_id=case_id,
                case_source_run=parent_state.get("case_source_run", key),
                reference_sha256=ref_hash,
                title=read(private / "source/reference.json")["data"].get("sourceTitle")
                or case_id,
                stage="queued",
                created=now(),
                updated=now(),
            ),
        )
        os.rename(stage, folder)
    return folder


def generate(run):
    state(run, stage="generating", error=None)
    try:
        runner.generate(run)
    except Exception as exc:
        state(run, stage="generation_failed", error=str(exc))
        return
    adjudicate(run)


def adjudicate(run):
    state(run, stage="judging", error=None)
    try:
        verdict = runner.judge(run, read(run / "private/rubric.json"))
        save(run / "verdict.json", verdict)
        state(run, stage="judged")
    except Exception as exc:
        state(run, stage="judge_failed", error=str(exc))
        return
    if read(run / "review.json", {}).get("submitted"):
        import feedback

        feedback.prepare(run)


def detail(run):
    summary = brief(run)
    bundle = read(run / "bundle.json")
    review = read(run / "review.json")
    if bundle:
        sides = {
            s: {k: v for k, v in value.items() if k in ("title", "body", "images")}
            for s, value in bundle["sides"].items()
        }
        for s, value in sides.items():
            value["images"] = [
                f"/api/runs/{run.name}/assets/{s}/{name}" for name in value["images"]
            ]
        summary["bundle"] = {"sides": sides}
    raw = read(run / "state.json")
    stages = {
        "generating": "开始生成",
        "judging": "匿名配对完成，开始阅卷",
        "judged": "阅卷完成",
        "generation_failed": "生成失败",
        "judge_failed": "阅卷失败",
        "generation_interrupted": "生成中断",
        "judge_interrupted": "阅卷中断",
    }
    events = [dict(label="冻结输入，创建任务", time=raw["created"])]
    history = raw.get("history", [dict(stage=raw["stage"], time=raw["updated"])])
    events.extend(
        dict(label=stages[e["stage"]], time=e["time"])
        for e in history
        if e["stage"] in stages
    )
    if review and review.get("submitted") and review.get("time"):
        events.append(dict(label="运营提交原票", time=review["time"]))
    summary["milestones"] = sorted(events, key=lambda e: e["time"])
    summary["review"] = review
    d = read(run / "private/source/reference.json")["data"]
    summary["reference"] = dict(
        title=d.get("sourceTitle"),
        body=d.get("sourceContent"),
        comments=d.get("comments"),
        images=[
            f"/api/runs/{run.name}/references/{i+1}"
            for i in range(len(d["sourceImageUrls"]))
        ],
    )
    if summary["submitted"] and (run / "verdict.json").exists():
        selection = read(run / "private/selection.json")
        mapping = read(run / "private/keys/lift.json")["j1"]["dev-1"]
        configs = read(run / "private/production-configs.json")
        if configs:
            summary["production_configs"] = {
                label: configs[side] for label, side in mapping.items()
            }
        summary.update(
            verdict=read(run / "verdict.json"),
            identities={s: selection["skill_" + side] for s, side in mapping.items()},
            judge_version=selection["judge_version"],
            rationales={s: w["rationale"] for s, w in bundle["sides"].items()},
            optimization=read(run / "optimization/prepared/feedback.json"),
            retained=read(run / "retained.json"),
        )
    return summary


def brief(run):
    raw = read(run / "state.json")
    result = {
        k: raw.get(k)
        for k in [
            "id",
            "parent",
            "round",
            "case_id",
            "title",
            "created",
            "updated",
            "stage",
            "reference_sha256",
        ]
    }
    result.update(
        has_bundle=(run / "bundle.json").exists(),
        submitted=read(run / "review.json", {}).get("submitted", False),
        optimization_status=read(run / "feedback-request.json", {}).get("status"),
    )
    if raw.get("error"):
        result["error"] = (
            "执行中断。请查看本轮私有执行日志。"  # No paths or side identities in blind API.
        )
    return result


def knowledge_usage(runs, node):
    """Return only revealed rounds, using the evidence and skill frozen in that round."""
    if node["kind"] not in ("card", "source"):
        return []
    result = []
    for recall_path in sorted(runs.glob("*/private/knowledge/recall.json")):
        run = recall_path.parents[2]
        if not (run / "verdict.json").is_file() or not read(
            run / "review.json", {}
        ).get("submitted"):
            continue
        private = run / "private"
        recall = read(recall_path)
        mapping = read(private / "keys/lift.json")["j1"]["dev-1"]
        sides = read(run / "bundle.json")["sides"]
        selection = read(private / "selection.json")
        for stage, cards in recall["matches"].items():
            for c in cards:
                if not (
                    node["id"] == c["id"]
                    if node["kind"] == "card"
                    else node["id"] in c["evidence"]
                ):
                    continue
                for alias, side in mapping.items():
                    skill = "previous" if side == "a" else "snapshot"
                    if not (private / skill / "scripts/recall_knowledge.py").is_file():
                        continue
                    pattern = (
                        r"(?<![A-Za-z0-9_-])"
                        + re.escape(c["id"])
                        + r"(?![A-Za-z0-9_-])"
                    )
                    excerpt = next(
                        (
                            line
                            for line in sides[alias].get("rationale", "").splitlines()
                            if re.search(pattern, line)
                        ),
                        "",
                    )
                    result.append(
                        dict(
                            run_id=run.name,
                            side=alias,
                            stage=stage,
                            card_id=c["id"],
                            snapshot=recall["snapshot"],
                            skill_id=selection["skill_" + side],
                            evidence=c["evidence"],
                            citation=excerpt,
                        )
                    )
    return result
