"""Immutable, stage-scoped production recipes for the evaluation console."""

import re

import versions
from common import canonical, filelock, need, now, read, save, sha, text_field

STAGES = ("template", "content")
PROVIDERS = ("codex", "bailian", "jev")
TEMPLATE_SKILL = """从参考封面和内页提取可以复用的模板。
逐页记录元素的位置、层级与可替换范围，标出必须保留的图层。
把文案拆成读者问题、标题结构和内页承诺。用占位符替换客户专属事实。
交付封面替换规则、笔记替换规则和检查清单，每条规则标明参考页。"""


def records(runs, stage):
    need(stage in STAGES, "生产环节不存在", 404)
    return read(runs / ".versions" / "production" / (stage + ".json"), [])


def lookup(runs, stage, key):
    for row in records(runs, stage):
        if row["id"] == key:
            return row
    need(False, "该生产环节没有此配置版本", 404)


def register(runs, stage, body):
    need(stage in STAGES, "生产环节不存在", 404)
    provider = body.get("provider")
    model = text_field(body, "model", 120)
    need(
        provider in PROVIDERS and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]*", model),
        "服务或模型标识无效",
    )
    need(provider == "codex" or model != "default", "请填写服务的具体模型标识")
    config = dict(stage=stage, provider=provider, model=model)
    if stage == "content" or body.get("skill_id"):
        skill = body.get("skill_id")
        name = versions.skill_family(versions.content(runs, "skills", skill))
        if stage == "template":
            need(name == "tuxu-produce-template", "请选择模板生产 Skill 的版本")
        else:
            need(name != "tuxu-produce-template", "模板生产 Skill 用于制作模板")
        config["skill_id"] = skill
    else:
        config["instructions"] = text_field(body, "instructions", 60000)
    note = text_field(body, "note", 500)
    parent = body.get("parent")
    key = "config-" + sha(canonical(config))
    home = runs / ".versions" / "production"
    with filelock(home / ".lock"):
        rows = records(runs, stage)
        if parent is not None:
            need(any(row["id"] == parent for row in rows), "父版本与生产环节不匹配")
        for row in rows:
            if row["id"] == key:
                return row
        need(not rows or parent, "请指定要修改的父版本")
        row = dict(
            id=key,
            number=len(rows) + 1,
            parent=parent,
            created=now(),
            note=note,
            config=config,
        )
        save(home / (stage + ".json"), [*rows, row])
        return row


def initialize(runs, skill, knowledge_skill):
    for stage, fields in (
        ("content", dict(skill_id=skill, note="本地评测基线")),
        ("template", dict(instructions=TEMPLATE_SKILL, note="本地模板拆解示例")),
    ):
        if not records(runs, stage):
            base = register(
                runs, stage, dict(provider="codex", model="default", **fields)
            )
            if stage == "content" and knowledge_skill != skill:
                register(
                    runs,
                    stage,
                    dict(
                        base["config"],
                        skill_id=knowledge_skill,
                        parent=base["id"],
                        note="同一模型配置，使用知识版 Skill",
                    ),
                )


def resolve(runs, selection):
    """Bind creative Skills from the selected recipes, also for retries/child runs."""
    if "config_a" not in selection and "config_b" not in selection:
        return selection, {}
    pair = {
        side: lookup(runs, "content", selection.get("config_" + side)) for side in "ab"
    }
    need(pair["a"]["id"] != pair["b"]["id"], "请选择不同的内容生产配置")
    selection = dict(selection)
    for side, row in pair.items():
        cfg = row["config"]
        need(cfg["provider"] == "codex", "本地内容执行器仅支持 Codex 配置", 409)
        field = "skill_" + side
        need(
            selection.get(field, cfg["skill_id"]) == cfg["skill_id"],
            "配置引用的创作版本不一致",
        )
        selection[field] = cfg["skill_id"]
    return selection, pair
