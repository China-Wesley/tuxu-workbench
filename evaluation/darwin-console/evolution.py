import versions
import runner
import feedback
from common import *


def retain(run, choice):
    need(
        (run / "verdict.json").exists()
        and read(run / "review.json", {}).get("submitted"),
        "完成评审后可保留",
        409,
    )
    need(choice in ("previous", "candidate"), "保留选项无效")
    sel = read(run / "private/selection.json")
    key = sel["skill_a" if choice == "previous" else "skill_b"]
    need(key != "bare", "裸模型没有可下载的 Skill")
    record = dict(choice=choice, version=key, time=now())
    save(run / "retained.json", record)
    return record


def apply(run):
    retained = read(run / "retained.json")
    need(retained, "请先选择保留版本", 409)
    target = BASE / "SKILL.md"
    previous = target.read_bytes()
    new = versions.content(run.parent, "skills", retained["version"]).encode()
    if new == previous:
        return retained
    cursor = run
    allowed = set()
    catalog = {v["id"]: v for v in versions.ensure_catalog(run.parent)["skills"]}
    visited = set()
    while cursor:
        sel = read(cursor / "private/selection.json")
        for key in ("skill_a", "skill_b"):
            version = sel[key]
            while version in catalog and version not in visited:
                visited.add(version)
                allowed.add(versions.content(run.parent, "skills", version).encode())
                version = catalog[version].get("parent")
        parent = read(cursor / "state.json").get("parent")
        cursor = run.parent / parent if parent else None
    need(previous in allowed, "基础 Skill 已变更，请核对后再写回", 409)
    atomic(run / "applied-backups" / (sha(previous) + ".md"), previous)
    atomic(target, new)
    return retained


def calibrate(run, body):
    need(
        read(run / "review.json", {}).get("submitted")
        and (run / "verdict.json").exists(),
        "请先完成当轮评审",
        409,
    )
    rule = text_field(body, "rule")
    base = versions.ensure_catalog(run.parent)["default_judge"]
    rubric = dict(read(run / "private/rubric.json"), rule=rule)
    key = uid()
    folder = run / "calibrations" / key
    save(folder / "state.json", dict(id=key, status="queued", base=base, rubric=rubric))
    return folder


def run_calibration(run, folder):
    record = read(folder / "state.json")
    try:
        verdict = runner.judge(run, record["rubric"], "calibrate-" + folder.name)
        record.update(
            status="ready",
            verdict=verdict,
            agreement=feedback.agreement(
                read(run / "review.json"), read(run / "verdict.json"), verdict
            ),
        )
    except Exception as exc:
        record.update(status="failed", error=str(exc))
    save(folder / "state.json", record)


def activate(run, revision):
    record = read(run / "calibrations" / ident(revision) / "state.json")
    need(record and record["status"] == "ready", "试评尚未就绪", 409)
    runs = run.parent
    with LOCK:
        version = versions.register(
            runs,
            "judges",
            record["rubric"],
            record["base"],
            run.name,
            "人工启用试评判据",
        )
        folder = runs / ".versions"
        with filelock(folder / ".lock"):
            catalog = read(folder / "imports.json")
            need(
                catalog["default_judge"] in {record["base"], version},
                "常用评委基线已经变化",
                409,
            )
            catalog["default_judge"] = version
            save(folder / "imports.json", catalog)
    return dict(version=version)
