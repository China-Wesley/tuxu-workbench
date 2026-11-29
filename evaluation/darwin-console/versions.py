import shutil
from common import *

DEFAULT = dict(
    prompt="你是独立盲评评委。先看各页实图，再核对标题、正文、依据与参考。对两侧使用相同检查项。描述观察到的证据。",
    checks=[
        "交付完整",
        "封面缩略图可读且有点击理由",
        "内页有新增信息且主题一致",
        "价格或效果承诺有据",
        "创作依据对应成品",
    ],
    rule="分别判断封面、内页与整份文案的可采纳性。",
    fact_check_prompt="逐条核对可验证的事实指控，写明证据所在页。",
    response_schema={
        "test": "dev-1",
        "prefer": ["A", "B", "tie"],
        "item_choices": ["A", "B", "none", "tie"],
    },
)


def location(runs, kind, key):
    prefix = "skill" if kind == "skills" else "judge"
    need(
        isinstance(key, str) and re.fullmatch(prefix + r"-[a-f0-9]{64}", key),
        "无效版本 ID",
    )
    p = runs / ".versions" / kind / key
    need(p.exists(), "版本不存在", 404)
    return p


def skill_family(text):
    parts = text.split("---\n", 2)
    match = re.search(r"^name:[ \t]*([^\n]+)$", parts[1], re.M) if len(parts) == 3 else None
    return match[1].strip().strip("'").strip('"') if match else None


def clean_files(source):
    for p in sorted(source.rglob("*")):
        rel = p.relative_to(source)
        if any(
            s
            in {
                ".git",
                "__pycache__",
                "examples",
                "tests",
                "test-prompts.json",
                ".DS_Store",
            }
            or s.endswith(".pyc")
            for s in rel.parts
        ):
            continue
        need(not p.is_symlink(), "版本不可包含符号链接")
        if p.is_file():
            yield p, rel.as_posix()


def register(runs, kind, source, parent, origin, note):
    directory = runs / ".versions"
    with LOCK, filelock(directory / ".lock"):
        index = read(directory / "imports.json", {"skills": [], "judges": []})
        if parent:
            location(runs, kind, parent)
        if kind == "skills":
            checked = json.loads(py(DARWIN, "check", source, "--json"))
            need(len(checked) == 1 and not checked[0]["errors"], "Skill 静态检查失败")
            h = hashlib.sha256()
            entries = list(clean_files(source))
            for p, rel in entries:
                raw = p.read_bytes()
                h.update(
                    canonical([rel, bool(p.stat().st_mode & 0o111), len(raw)])
                    + b"\x00"
                    + raw
                )
            key = "skill-" + h.hexdigest()
        else:
            need(
                isinstance(source, dict) and set(source) == set(DEFAULT),
                "评委字段不完整",
            )
            for k in ("prompt", "fact_check_prompt", "rule"):
                text_field(source, k)
            need(
                isinstance(source["checks"], list)
                and 1 <= len(source["checks"]) <= 50
                and all(isinstance(x, str) and x.strip() for x in source["checks"]),
                "检查项无效",
            )
            need(isinstance(source["response_schema"], dict), "评委 schema 无效")
            key = "judge-" + sha(canonical(source))
        if any(v["id"] == key for v in index[kind]):
            return key
        target = directory / kind / key
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists():
            with tempfile.TemporaryDirectory(dir=directory) as td:
                tmp = Path(td) / "version"
                tmp.mkdir()
                if kind == "skills":
                    for p, rel in entries:
                        (tmp / rel).parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(p, tmp / rel)
                else:
                    save(tmp / "rubric.json", source)
                os.rename(tmp, target)
        index[kind].append(
            dict(
                id=key,
                number=len(index[kind]) + 1,
                parent=parent,
                source_run=origin,
                **({"name":skill_family((target / "SKILL.md").read_text())} if kind == "skills" else {}),
                note=note,
                created=now(),
            )
        )
        index.setdefault("default_skill" if kind == "skills" else "default_judge", key)
        save(directory / "imports.json", index)
        return key


def register_skill(runs, directory, parent=None, origin=None, note="基础创作"):
    return register(runs, "skills", directory, parent, origin, note)


def ensure_catalog(runs):
    with LOCK:
        index = read(runs / ".versions/imports.json", {})
        if not index.get("skills"):
            register_skill(runs, BASE)
        if not index.get("judges"):
            register(runs, "judges", DEFAULT, None, None, "默认盲评规则")
        return read(runs / ".versions/imports.json")


def content(runs, kind, key):
    p = location(runs, kind, key)
    return (p / "SKILL.md").read_text() if kind == "skills" else read(p / "rubric.json")


def revise(runs, kind, parent, value, note, origin=None):
    if kind == "judges":
        return register(runs, kind, value, parent, origin, note)
    need(isinstance(value, str) and 0 < len(value) <= 120000, "Skill 正文无效")
    with tempfile.TemporaryDirectory() as td:
        folder = Path(td) / "xhs-reference-to-post"
        shutil.copytree(location(runs, kind, parent), folder)
        (folder / "SKILL.md").write_text(value)
        return register_skill(runs, folder, parent, origin, note)
