"""Production-side reader of immutable versions owned by this workspace."""

import hashlib
import json
import re

TEMPLATE_SKILL = "tuxu-produce-template"
SELECTION_SKILL = "tuxu-select-template"


def read_json(path, default):
    return json.loads(path.read_bytes()) if path.exists() else default


def active_id(data, stage):
    return read_json(data / "evaluation" / "active.json", {}).get(stage)


def evaluation_model(data, stage, selection=None, version=None):
    """Default new evaluations to the newest usable Codex CLI recipe for the stage."""
    if selection is not None and version:
        raise ValueError("每组只能选用一套模型设置")
    if version:
        cfg = binding(data, stage, version)
        return {k:cfg[k] for k in ("id","provider","model","number")}
    records = read_json(data/"evaluation/runs/.versions/production"/(stage+".json"), [])
    provider = selection["provider"] if selection is not None else "codex"
    for row in sorted(records, key=lambda x:x["number"], reverse=True):
        try:
            cfg = binding(data, stage, row["id"])
        except (ValueError, KeyError, OSError):
            continue
        if cfg["provider"] == provider and (selection is None or cfg["model"] == selection["model"]):
            return {k:cfg[k] for k in ("id","provider","model","number")}
    model = dict(provider="codex",model="default") if selection is None else selection
    return {"id":"run-model-"+hashlib.sha256(json.dumps(model,sort_keys=True).encode()).hexdigest()[:16], **model}


def model_choice(value):
    if value is None:
        return None
    if (not isinstance(value,dict) or set(value)!={"provider","model"} or value["provider"] not in ("codex","bailian")
            or not isinstance(value["model"],str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,119}",value["model"])
            or (value["provider"]=="bailian" and value["model"]=="default")):
        raise ValueError("请为本次执行选择服务并填写有效的模型标识")
    return dict(provider=value["provider"],model=value["model"])


def binding(data, stage, key=None):
    key = key or active_id(data, stage)
    if not key:
        return None
    home = data / "evaluation/runs/.versions"
    rows = read_json(home / "production" / (stage + ".json"), [])
    row = next((x for x in rows if x["id"] == key), None)
    if row is None:
        raise ValueError("所选生产配置版本不存在")
    config = row["config"]
    if config["stage"] != stage or config["provider"] not in ("bailian", "codex"):
        raise ValueError("当前工作台的此环节支持百炼或 Codex")
    snapshot = dict(id=key, number=row["number"], **config)
    if stage == "content" or config.get("skill_id"):
        skill_id = config["skill_id"]
        expected = TEMPLATE_SKILL if stage == "template" else "tuxu-render-note"
        snapshot.update(archived_skill(data, skill_id, expected))
    return snapshot


def archived_skill(data, skill_id, expected):
    if not isinstance(skill_id,str) or not re.fullmatch(r"skill-[a-f0-9]{64}", skill_id):
        raise ValueError("无效的生产 Skill 版本")
    path=data / "evaluation/runs/.versions/skills" / skill_id / "SKILL.md"
    if not path.is_file():
        raise ValueError("未找到指定的 Skill 版本")
    text=path.read_text()
    parts=text.split("---\n",2)
    name=re.search(r"^name:[ \t]*([^\n]+)$", parts[1], re.M) if len(parts)==3 else None
    if not name or name[1].strip().strip("'\"")!=expected:
        raise ValueError("此生产环节需要 "+expected+" 或其派生版本")
    return dict(instructions=parts[2].split("## 从 Codex 单独调用",1)[0].strip(),
                skill_sha256=hashlib.sha256(text.encode()).hexdigest())
