from common import *
import shutil

STAGES = {
    "topic": ("选题 读者 问题", 1),
    "cover": ("封面 主体 缩略图 承诺", 2),
    "inner": ("内页 步骤 新增信息", 1),
    "copy": ("标题 正文 价值 事实", 1),
}

CARD_STAGES = (*STAGES, "review")


def parse_card(path):
    raw = path.read_text()
    sections = raw.split("---\n", 2)
    if len(sections) != 3 or sections[0]:
        return None
    meta = {}
    for line in sections[1].splitlines():
        key, sep, value = line.partition(":")
        if sep:
            value = value.strip()
            meta[key] = json.loads(value) if value.startswith(("[", '"')) else value
    if meta.get("id") != path.stem or meta.get("stage") not in CARD_STAGES:
        return None
    return dict(meta, body=sections[2].strip(), revision=sha(raw.encode()), path=path)


def structure(vault=VAULT):
    cards = [
        c for p in sorted((vault / "wiki/xhs").rglob("*.md")) if (c := parse_card(p))
    ]
    sources = read(vault / "xhs-sources.json", []) + [
        read(p) for p in sorted((vault / "wiki/meta/xhs-sources").glob("*.json"))
    ]
    nodes = [
        dict(
            {k: v for k, v in c.items() if k != "path"},
            kind="card",
            directory=c["path"].parent.name,
        )
        for c in cards
    ]
    nodes.extend(dict(s, kind="source") for s in sources)
    nav = vault / "wiki/xhs/xhs-playbook.md"
    if nav.is_file():
        raw = nav.read_text()
        heading = next(
            (line[2:].strip() for line in raw.splitlines() if line.startswith("# ")),
            nav.stem,
        )
        nodes.append(
            dict(
                id=nav.stem,
                kind="navigation",
                title=heading,
                body=raw,
                directory="wiki/xhs",
                revision=sha(raw.encode()),
            )
        )
    ids = {x["id"] for x in nodes}
    need(len(ids) == len(nodes), "卡片、来源与导航页 ID 必须唯一")
    edges = []
    for node in nodes:
        if node["kind"] == "source":
            continue
        links = re.findall(
            r"\[\[([^\]|#]+)(?:#[^\]|]*)?(?:\|[^\]]+)?\]\]", node["body"]
        )
        for kind, targets in [
            ("出处", node.get("evidence", [])),
            (
                "导航" if node["kind"] == "navigation" else "关联",
                [Path(t).stem for t in links],
            ),
        ]:
            edges.extend(
                dict(source=node["id"], target=t, kind=kind)
                for t in dict.fromkeys(targets)
                if t in ids and t != node["id"]
            )
    return dict(nodes=nodes, edges=edges)


def serialize(card):
    meta = {
        k: card[k]
        for k in (
            "id",
            "type",
            "title",
            "publish_to",
            "status",
            "stage",
            "tags",
            "evidence",
        )
    }
    return (
        "---\n"
        + "".join(
            k + ": " + json.dumps(v, ensure_ascii=False) + "\n" for k, v in meta.items()
        )
        + "---\n"
        + card["body"].strip()
        + "\n"
    )


def snapshot(dest, reference, extra="", vault=VAULT):
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "wiki").mkdir(exist_ok=True)
    graph = structure(vault)
    cards = [
        c
        for c in graph["nodes"]
        if c["kind"] == "card"
        and c.get("status") == "active"
        and c.get("publish_to") == "xhs"
    ]
    evidence = {s for c in cards for s in c.get("evidence", [])}
    sources = [
        s for s in graph["nodes"] if s["kind"] == "source" and s["id"] in evidence
    ]
    records = {}
    for c in cards:
        need(set(c.get("evidence", [])) <= {s["id"] for s in sources}, "知识卡出处缺失")
        src = next((vault / "wiki/xhs").rglob(c["id"] + ".md"))
        target = dest / src.relative_to(vault)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, target)
        records[target.relative_to(dest).as_posix()] = c
    save(dest / "sources.json", sources)
    summary = sha(
        canonical([[p, c["revision"]] for p, c in sorted(records.items())])
        + canonical(sources)
    )
    matches = {}
    if cards:
        for script, args in [
            ("contextual-prefix.py", ["--all", "--no-llm"]),
            ("bm25-index.py", ["build"]),
        ]:
            py(TOOLS / script, "--vault", dest, *args)
        data = read(reference)["data"]
        context = " ".join(
            [
                str(data.get("sourceTitle") or "")[:90],
                str(data.get("sourceContent") or "")[:160],
            ]
            + [
                str(c["content"])[:40]
                for c in data.get("comments") or []
                if isinstance(c, dict) and c.get("content")
            ][:2]
        )
        for stage, (words, limit) in STAGES.items():
            hits = json.loads(
                py(
                    TOOLS / "retrieve.py",
                    "--vault",
                    dest,
                    "--top",
                    "10",
                    "--no-rerank",
                    "--explain",
                    "--",
                    f"{context} {words} {extra}",
                )
            )["candidates"]
            relevant = [
                (records[h["page_path"]], h["bm25_score"])
                for h in hits
                if h["page_path"] in records
                and h["bm25_score"] > 0
                and records[h["page_path"]]["stage"] == stage
            ]
            matches[stage] = [
                dict(
                    id=c["id"],
                    title=c["title"],
                    body=c["body"],
                    evidence=c["evidence"],
                    score=s,
                )
                for c, s in relevant[:limit]
            ]
    result = dict(
        snapshot=summary, published_count=len(cards), matches=matches, sources=sources
    )
    save(dest / "recall.json", result)
    return result
