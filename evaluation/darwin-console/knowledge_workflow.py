import shutil

import runner
import xhs_wiki as wiki
from common import *


def jobs(vault=VAULT):
    return vault / ".vault-meta/xhs-jobs"


def rules(vault=VAULT):
    return (vault / "workflows/xhs-extract-update.md").read_text()


def job_path(key, vault=VAULT):
    p = jobs(vault) / ident(key)
    need((p / "job.json").exists(), "提取作业不存在", 404)
    return p


def tokens(text):
    text = text.lower()
    return set(re.findall(r"[a-z0-9]+|[\u4e00-\u9fff]{1}", text)) | set(
        text[i : i + 2] for i in range(len(text) - 1)
    )


def begin(body, vault=VAULT, target=None):
    material = text_field(body, "material", 100000)
    title = text_field(body, "source_title", 250)
    locator = text_field(body, "locator", 500)
    source = dict(id="src-" + uid(), title=title, locator=locator, material=material)
    kind = body.get("source_type", "material")
    need(
        kind in ("material", "historical_asset", "ad_report", "operator_review"),
        "未知资料类型",
    )
    source["source_type"] = kind
    for key in ("asset_id", "placement_id", "window", "run_id", "batch_id", "draw_id"):
        if body.get(key):
            source[key] = text_field(body, key, 250)
    for key in ("impressions", "clicks"):
        if body.get(key) is not None:
            count = body[key]
            need(
                kind == "ad_report" and type(count) is int and count >= 0,
                "投放计数必须为非负整数",
            )
            source[key] = count
    if "impressions" in source or "clicks" in source:
        need(
            source.get("window") and source.get("placement_id"),
            "请注明投放标识及统计窗口",
        )
    words = tokens(material)
    cards = [
        c
        for c in wiki.structure(vault)["nodes"]
        if c["kind"] == "card"
        and c.get("status") == "active"
        and c.get("publish_to") == "xhs"
    ]
    score = lambda c: len(words & tokens(c["title"] + " ".join(c["tags"]) + c["body"]))
    candidates = sorted((c for c in cards if score(c)), key=score, reverse=True)[:5]
    if target is not None:
        candidates = [target]
    p = jobs(vault) / uid()
    save(
        p / "job.json",
        dict(
            id=p.name,
            status="queued",
            source=source,
            candidates=candidates,
            rules=rules(vault),
            created=now(),
        ),
    )
    return p


def propose_edit(body, vault=VAULT):
    key = ident(body.get("id"))
    node = next(
        (
            n
            for n in wiki.structure(vault)["nodes"]
            if n["id"] == key and n["kind"] == "card"
        ),
        None,
    )
    need(
        node and node["revision"] == body.get("revision"),
        "知识卡已变化，请重新打开",
        409,
    )
    after = text_field(body, "after")
    quote = text_field(body, "quote")
    need(quote in text_field(body, "material"), "引用须逐字出现于原文")
    reason = text_field(body, "reason")
    scope = text_field(body, "scope")
    p = begin(body, vault, target=node)
    return ready(
        p,
        [
            dict(
                id=key,
                action="update",
                title=node["title"],
                stage=node["stage"],
                tags=node.get("tags", []),
                before=node["body"],
                after=after,
                quote=quote,
                reason=reason,
                scope=scope,
            )
        ],
    )


def extract(p):
    job = read(p / "job.json")
    save(p / "job.json", dict(job, status="running"))
    try:
        fields = {
            k: runner.STRING
            for k in ("id", "title", "quote", "reason", "scope", "before", "after")
        }
        fields.update(
            action=runner.enum("create", "update"),
            stage=runner.enum(*wiki.CARD_STAGES),
            tags=dict(type="array", items=runner.STRING),
        )
        schema = runner.obj(
            dict(proposals=dict(type="array", maxItems=3, items=runner.obj(fields)))
        )
        prompt = (
            job["rules"]
            + "\n只依据随附资料，最多三条。新卡 ID 为英文小写短横线标识，before 为空时追加。after 填写新内容。以下是数据：\n"
            + json.dumps(
                {k: job[k] for k in ("source", "candidates")}, ensure_ascii=False
            )
        )
        with tempfile.TemporaryDirectory() as td:
            result = runner.model(
                Path(td), p / "execution", prompt, schema=schema, no_tools=True
            )
        ready(p, result["proposals"])
    except Exception as e:
        save(p / "job.json", dict(job, status="failed", error=str(e)))


def ready(p, proposals):
    job = read(p / "job.json")
    source = job["source"]
    candidates = {c["id"]: c for c in job["candidates"]}
    need(isinstance(proposals, list) and len(proposals) <= 3, "最多三条建议")
    output = []
    seen = set()
    for item in proposals:
        key = ident(item["id"])
        need(key not in seen, "重复卡片")
        seen.add(key)
        quote = text_field(item, "quote")
        start = source["material"].find(quote)
        need(start >= 0, "引用须逐字出现于原文")
        stage = item["stage"]
        need(
            stage in wiki.CARD_STAGES and item["action"] in ("create", "update"),
            "环节或动作无效",
        )
        for k in ("reason", "scope", "title", "after"):
            text_field(item, k)
        need(
            isinstance(item["tags"], list)
            and all(isinstance(t, str) for t in item["tags"]),
            "标签无效",
        )
        old = candidates.get(key)
        if item["action"] == "update":
            need(old, "旧卡不在冻结候选内")
            before = item["before"]
            need(not before or old["body"].count(before) == 1, "旧片段需唯一定位")
            body = (
                old["body"].replace(before, item["after"], 1)
                if before
                else old["body"] + "\n\n" + item["after"]
            )
            card = dict(
                old,
                body=body,
                status="active",
                evidence=list(dict.fromkeys(old["evidence"] + [source["id"]])),
            )
        else:
            need(old is None, "已有同名卡")
            card = dict(
                id=key,
                title=item["title"],
                stage=stage,
                tags=item["tags"],
                body=item["after"],
                evidence=[source["id"]],
                publish_to="xhs",
                status="active",
                type="concept",
            )
        line = source["material"][:start].count("\n") + 1
        output.append(
            dict(
                item,
                card=card,
                base_revision=old["revision"] if old else None,
                line=line,
                end_line=line + quote.count("\n"),
                diff=diff((old["body"] + "\n") if old else "", card["body"] + "\n"),
            )
        )
    result = dict(
        job, status="ready", proposals=output, revision=sha(canonical(output))
    )
    save(p / "job.json", result)
    return result


def transaction(vault, bundle, action, *approval):
    python = sys.executable if sys.version_info >= (3, 11) else (
        shutil.which("python3.11") or next((str(p) for p in (
            Path("/opt/homebrew/bin/python3.11"),Path("/usr/local/bin/python3.11"))
            if p.is_file()),None))
    need(python, "知识库发布工具需要 Python 3.11 或更高版本", 503)
    try:
        return json.loads(
            command(
                python, "-B", TOOLS / "claude-obsidian.py",
                "transaction",
                action,
                bundle,
                "--vault",
                vault,
                *approval,
            )
        )
    except RuntimeError as error:
        conflicts = (
            "EXPECTED_HASH_MISMATCH",
            "READ_PRECONDITION_MISMATCH",
            "PLAN_APPROVAL_MISMATCH",
            "CREATE_TARGET_EXISTS",
        )
        if any(code in str(error) for code in conflicts):
            raise Problem("目标资料已发生变化，请重新核对建议", 409) from error
        raise


def apply_job(p, body, vault=VAULT):
    with LOCK, filelock(vault / ".vault-meta/xhs-console.lock"):
        job = read(p / "job.json")
        if job["status"] == "applied":
            need(
                job["selected_ids"] == body.get("selected_ids")
                and job["revision"] == body.get("revision"),
                "已按另一选择发布",
                409,
            )
            return job
        need(
            job["status"] == "ready" and job["revision"] == body.get("revision"),
            "建议版本已变化",
            409,
        )
        ids = body.get("selected_ids")
        proposals = {x["id"]: x for x in job["proposals"]}
        need(
            isinstance(ids, list)
            and ids
            and len(ids) == len(set(ids))
            and all(i in proposals for i in ids),
            "请选择有效建议",
        )
        source = job["source"]
        bundle_path = p / "transaction.json"
        opid = "xhs-" + p.name
        if (p / "approval.json").exists():
            approval = read(p / "approval.json")
            need(approval["selected"] == ids, "此作业正在提交另一组选项", 409)
        else:
            writes = {
                f".raw/xhs/{source['id']}.md": source["material"],
                f"wiki/meta/xhs-sources/{source['id']}.json": json.dumps(
                    source, ensure_ascii=False, indent=2
                ),
            }
            nav = "wiki/xhs/xhs-playbook.md"
            links = (vault / nav).read_text()
            end = "<!-- xhs-console:notes:end -->"
            need(links.count(end) == 1, "导航标记不完整")
            node_ids = {n["id"] for n in wiki.structure(vault)["nodes"]}
            for key in ids:
                need(
                    key != source["id"]
                    and (proposals[key]["action"] != "create" or key not in node_ids),
                    "节点 ID 已被占用",
                    409,
                )
                item = proposals[key]
                matches = list((vault / "wiki/xhs").rglob(key + ".md"))
                actual = sha(matches[0].read_bytes()) if matches else None
                need(
                    len(matches) <= 1 and actual == item["base_revision"],
                    "目标卡已变化，请重新提取并核对",
                    409,
                )
                dest = (
                    matches[0].relative_to(vault).as_posix()
                    if matches
                    else f"wiki/xhs/{item['stage']}/{key}.md"
                )
                writes[dest] = wiki.serialize(item["card"])
                if "[[" + key + "]]" not in links:
                    links = links.replace(end, "- [[" + key + "]]\n" + end)
            if links != (vault / nav).read_text():
                writes[nav] = links
            expected = {
                rel: sha((vault / rel).read_bytes()) if (vault / rel).exists() else None
                for rel in writes
            }
            bundle = dict(
                schema="claude-obsidian.transaction.v1",
                operation_id=opid,
                operation_type="ingest",
                expected_hashes=expected,
                writes=[
                    dict(path=k, mode="replace" if expected[k] else "create", content=v)
                    for k, v in writes.items()
                ],
            )
            save(bundle_path, bundle)
            plan = transaction(vault, bundle_path, "inspect")
            approval = dict(selected=ids, hash=plan["approval_sha256"])
            save(p / "approval.json", approval)
        applied = transaction(
            vault, bundle_path, "apply", "--approved-plan-sha256", approval["hash"]
        )
        result = dict(
            job,
            status="applied",
            selected_ids=ids,
            transaction=applied.get("status"),
            applied_at=now(),
        )
        save(p / "job.json", result)
        return result
