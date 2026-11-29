"""Run a matched before/after brief trial against completed, isolated Tuxu handoffs."""

import argparse
import concurrent.futures
import shutil
import secrets

from common import *
import runner
import studio

FIELDS = ("image", "title", "body", "tags")
DEFAULT_RUBRIC = dict(
    focus=["读者问题", "具体做法", "常见疑问"],
    criteria=dict(
        image="缩略图能辨认主体与主句，修改符合模板及锁定图层要求。",
        title="标题指向具体读者问题，正文兑现承诺。",
        body="正文交代读者需要的信息，能在客户事实及参考材料中核实。",
        tags="标签与主题、客户和模板要求一致。",
    ),
)


def trial_rubric(value):
    need(isinstance(value, dict), "判据文件须为 JSON 对象")
    focus, criteria = value.get("focus"), value.get("criteria")
    need(
        isinstance(focus, list)
        and len(focus) == 3
        and all(isinstance(f, str) and f.strip() and len(f) <= 100 for f in focus),
        "请提供三个配对卡位",
    )
    need(
        isinstance(criteria, dict) and set(criteria) == set(FIELDS),
        "请提供封面、标题、正文、标签四条判据",
    )
    return dict(
        focus=focus, criteria={f: text_field(criteria, f, 2000) for f in FIELDS}
    )


S = runner.STRING
ARRAY = {"type": "array", "items": S}


def model(log, prompt, schema, images=(), create=False):
    # Fresh neutral working directory and fresh model session for every stage.
    with tempfile.TemporaryDirectory(prefix="studio-task-") as td:
        work = Path(td)
        copies = []
        for i, src in enumerate(images, 1):
            dst = work / f"page-{i}{src.suffix}"
            shutil.copyfile(src, dst)
            copies.append(dst)
        return runner.model(
            work, log, prompt, copies, schema, creation=create, no_tools=not create
        )


def prepare(runs, key, rubric=None):
    p = studio.directory(runs, key)
    config = read(studio.home(runs) / "preview-config.json")
    snap = read(p / "snapshot.json")
    handoff = read(p / "handoff.json")
    receipt = read(p / "preview-receipts.json")
    need(
        snap["sample"] and handoff and receipt and receipt.get("draw"),
        "需要已确认且在隔离库已入队的批次",
        409,
    )
    data = studio.home(runs) / "preview-data"
    os.environ["TUXU_DATA_DIR"] = str(data.resolve())
    sys.path.insert(0, str(Path(config["workbench"]) / "server"))
    from store import db, get, image_path, put
    from workflow import submit, job

    loc = p / "brief-trial"
    loc.mkdir(exist_ok=True)
    frozen = loc / "frozen.json"
    archived = read(frozen)
    protocol = trial_rubric(
        rubric if rubric is not None else archived or DEFAULT_RUBRIC
    )
    if archived:
        need(protocol == trial_rubric(archived), "本轮已冻结卡位与判据", 409)
    child = receipt["draw"]["drawId"]
    with db() as c:
        old = get(c, "draws", snap["drawId"])
        new = get(c, "draws", child)
        need(
            new["brief"] == handoff["draw"]["brief"] and old["brief"] == snap["brief"],
            "创作要求不匹配",
        )
        need(
            old["customer"] == new["customer"] and old["manual"] and new["manual"],
            "客户或模板选择模式不一致",
        )
        need(
            old["candidates"] == new["candidates"] and len(old["candidates"]) == 1,
            "需要同一份手选模板",
        )
        t = old["candidates"][0]
        need(t["id"] == handoff["draw"]["templateId"], "模板不匹配")
        # Freeze and verify every media object needed by the native renderer, including locked layers.
        refs = {
            t["renderSpec"]["source"],
            *(l["image"] for l in t["renderSpec"]["layers"]),
            *old["customer"].get("assets", {}).values(),
        }
        for ref in refs:
            f = image_path(ref)
            need(sha(f.read_bytes()) == f.stem, "模板或客户素材哈希不一致")
    # Each Tuxu session can have only one active draw. Isolate the control arm.
    control_session = str(
        uuid.uuid5(uuid.NAMESPACE_URL, "studio-trial-control/" + p.name)
    )
    with db(True) as c:
        if not c.execute(
            "select 1 from objects where kind='sessions' and id=?", (control_session,)
        ).fetchone():
            put(
                c,
                "sessions",
                dict(
                    id=control_session,
                    customerId=snap["customerId"],
                    title="原要求对照",
                    created=now(),
                ),
            )
    control = submit(
        dict(
            handoff["draw"],
            sessionId=control_session,
            requestId="brief-control-" + p.name,
            brief=old["brief"],
        ),
        True,
    )
    with db() as c:
        before = get(c, "draws", control["drawId"])
        need(
            before["customer"] == new["customer"]
            and before["candidates"] == new["candidates"],
            "对照抽卡发生输入漂移",
        )
        ids = {"before": before["jobIds"], "after": new["jobIds"]}
        for side, keys in ids.items():
            for i, jid in enumerate(keys):
                j = job(c, jid)
                need(
                    j["slot"] == i
                    and j["customerId"] == snap["customerId"]
                    and j["sessionId"]
                    == (control_session if side == "before" else snap["sessionId"]),
                    "制卡任务归属不匹配",
                )
    fixed = dict(
        customer=old["customer"],
        template=t,
        **protocol,
        source_draw=snap["drawId"],
        draws=dict(before=before["id"], after=new["id"]),
        briefs=dict(before=before["brief"], after=new["brief"]),
        jobs=ids,
        source_sha256=sha(canonical(sorted(refs))),
        customer_sha256=sha(canonical(old["customer"])),
        template_sha256=sha(canonical(t)),
        review=read(p / "review.json"),
        renderer_sha256=sha(
            (Path(config["workbench"]) / "server/layers.py").read_bytes()
        ),
    )
    if frozen.exists():
        need(read(frozen) == json.loads(canonical(fixed)), "试验冻结数据发生变化", 409)
    else:
        save(frozen, fixed)
    return p, loc, read(frozen)


def generate_card(loc, fixed, arm, slot):
    from store import db, image_path, media
    from workflow import validate_plan, job, save_job
    from layers import render, checks

    jid = fixed["jobs"][arm][slot]
    root = loc / "cards" / jid
    root.mkdir(parents=True, exist_ok=True)
    with filelock(root / "worker.lock"):
        with db() as c:
            j = job(c, jid)
        if j["status"] in ("review","needs_info") and (root / "proof.json").is_file():
            return
        t = fixed["template"]
        spec = t["renderSpec"]
        customer = fixed["customer"]
        brief = fixed["briefs"][arm]
        ctx = dict(
            customer=customer,
            template_note=spec["note"],
            template_rules=t["replacementRules"],
            layers=[
                {k: v for k, v in l.items() if k != "image"} for l in spec["layers"]
            ],
            focus=fixed["focus"][slot],
            brief=brief,
        )
        j.update(
            template=t,
            templateName=t["name"],
            directive=dict(focus=fixed["focus"][slot]),
            selection=dict(provider="手动指定"),
        )
        if "plan" not in j:
            save_job(j, "drafting")
            op = runner.obj(
                dict(
                    id=S,
                    action=runner.enum(
                        "keep",
                        "text",
                        "remove",
                        "recolor",
                        "replaceImage",
                        "needsInfo",
                        "needsAsset",
                    ),
                    text=S,
                    reason=S,
                )
            )
            schema = runner.obj(
                dict(
                    note=runner.obj(dict(title=S, body=S, tags=ARRAY)),
                    layers={"type": "array", "items": op},
                    warnings=ARRAY,
                )
            )
            prompt = "按客户已确认事实、模板双规则、卡位侧重及本批创作要求备一张图文卡。锁定层保持原样。按层给出操作。"
            for attempt in range(3):
                log = root / "draft" / uid()
                candidate = model(
                    log, prompt + json.dumps(ctx, ensure_ascii=False), schema
                )
                try:
                    plan = validate_plan(t, customer, candidate)
                except Exception as e:
                    if attempt == 2:
                        raise
                    ctx["revision"] = str(e)
                    continue
                audit = model(
                    root / "audit" / uid(),
                    "审核客户事实和模板规则。确有冲突才要求修订。"
                    + json.dumps(
                        dict(customer=customer, rules=t["replacementRules"], plan=plan),
                        ensure_ascii=False,
                    ),
                    runner.obj(dict(ok={"type": "boolean"}, issues=ARRAY)),
                )
                if audit["ok"]:
                    break
                ctx["revision"] = audit["issues"]
            need(audit["ok"], "备稿未通过核对")
            j["plan"] = dict(plan, audit=audit, draftMethod="独立 Codex 会话")
            save_job(j, "imaging")
        ops = {o["id"]: o for o in j["plan"]["layers"]}
        edits = [
            o
            for o in ops.values()
            if o["action"] in ("text", "recolor", "remove", "replaceImage")
        ]
        need(edits, "本次对照要求每卡实际生图")
        need(
            not any(o["action"] in ("needsAsset", "needsInfo") for o in ops.values()),
            "有待补素材或事实的卡片不能进入对照评审",
        )
        if "imageReceipt" not in j:
            log = root / "image" / uid()
            imgctx = dict(
                layers=ctx["layers"],
                size=spec["size"],
                rules=t["replacementRules"],
                edits=edits,
                note=j["plan"]["note"],
                brief=brief,
            )
            attachments = [image_path(spec["source"])] + [
                image_path(customer["assets"][o["id"]])
                for o in edits
                if o["action"] == "replaceImage"
            ]
            model(
                log,
                "用原生 image_generation 编辑第一张原始封面。交付一张新 PNG，保持输入长宽比例、版式和全部锁定区域。"
                "仅替换批准图层，在原位置遵循字型、字号、墨色和底色。图片完成后返回简短完成说明。"
                "须直接调用生图工具，不使用 shell 或其他图片。"
                + json.dumps(imgctx, ensure_ascii=False),
                runner.obj(dict(receipt=S)),
                attachments,
                True,
            )
            thread, originals = runner.origin_map(log)
            need(len(originals) == 1, "当前会话须有唯一生图原件")
            digest, original = next(iter(originals.items()))
            need(digest not in (image_path(spec["source"]).stem,), "生成图与模板相同")
            j["imageReceipt"] = dict(
                threadId=thread,
                filename=original.name,
                sha256=digest,
                image=media(original.read_bytes()),
                task="image:" + jid,
            )
            save_job(j, "finishing")
        quality={}
        result, changed = render(spec, j["imageReceipt"]["image"], ops, report=quality)
        tested, ocr = checks(spec, result, ops)
        actual = image_path(result)
        need(
            changed == 0 and actual.stem == sha(actual.read_bytes()),
            "成图或锁定区校验失败",
        )
        j["result"] = dict(
            image=result,
            outsideChangedPixels=changed,
            checks=tested,
            ocr=ocr,
            generationThread=j["imageReceipt"]["threadId"],
            missing=[],
            **quality,
        )
        shutil.copyfile(actual, root / "cover.png")
        save(root / "note.json", j["plan"]["note"])
        save(
            root / "proof.json",
            dict(
                input_hash=fixed["source_sha256"],
                original=j["imageReceipt"],
                final=actual.stem,
                outsideChangedPixels=changed,
                checks=tested,
                ocr=ocr,
                **quality,
            ),
        )
        save_job(j, "needs_info" if quality["layoutIssues"] or any(r["match"] is not True for r in tested) else "review")
        print("卡片完成", arm, slot + 1, actual.stem[:12], flush=True)


def generate(loc, fixed):
    with concurrent.futures.ThreadPoolExecutor(3) as pool:
        jobs = [
            pool.submit(generate_card, loc, fixed, side, i)
            for i in range(3)
            for side in ("before", "after")
        ]
        errors = []
        for f in concurrent.futures.as_completed(jobs):
            try:
                f.result()
            except Exception as exc:
                errors.append(str(exc))
                print("制卡异常", repr(exc), flush=True)
    need(not errors, " / ".join(errors))
    need(
        len({read(p)["original"]["threadId"] for p in loc.glob("cards/*/proof.json")})
        == 6,
        "未取得六次独立生图",
    )


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=Path, required=True)
    ap.add_argument("--batch", required=True)
    ap.add_argument(
        "--rubric", type=Path, help="含三个 focus 卡位和四项 criteria 的 JSON"
    )
    args = ap.parse_args()
    if args.rubric:
        need(args.rubric.is_file(), "判据文件不存在")
    runs = args.runs.resolve()
    loc = studio.directory(runs, args.batch) / "brief-trial"
    with filelock(loc / "trial.lock"):
        p, loc, fixed = prepare(
            runs, args.batch, read(args.rubric) if args.rubric else None
        )
        generate(loc, fixed)
        if (loc / "report.json").is_file():
            print("本轮盲评已经完成，沿用已归档选票。")
            sys.exit(0)
        from brief_review import conduct

        conduct(p, loc, fixed)
