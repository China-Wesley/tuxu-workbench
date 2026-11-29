import hashlib
import re
import sys
import unicodedata
from functools import lru_cache

from providers import ocr
from stage_settings import SELECTION_SKILL as SELECTOR, active_id, archived_skill, read_json
from store import DATA, ROOT, image_path, require

sys.path.append(str(ROOT / "evaluation/darwin-console"))
import content_knowledge

ORCHESTRATOR = "tuxu-produce-content"
RENDERER = "tuxu-render-note"
LAYER_REF = re.compile(r"[@＠]((?:P[1-9]\d*\.)?(?:BG|L\d+))(?![a-zA-Z0-9_])")


@lru_cache(maxsize=4)
def skill(name):
    source = (ROOT / ".agents" / "skills" / name / "SKILL.md").read_text()
    body = source.split("---\n", 2)[2].split("## 从 Codex 单独调用", 1)[0].strip()
    digest = hashlib.sha256(source.encode()).hexdigest()
    ref = {"name":name, "sha256":digest}
    if name==ORCHESTRATOR:
        catalog=DATA/"evaluation/runs/.versions"
        version=read_json(catalog/"workbench-skills.json",{}).get(name)
        if version and re.fullmatch(r"skill-[a-f0-9]{64}",version):
            archived=catalog/"skills"/version/"SKILL.md"
            if archived.is_file() and hashlib.sha256(archived.read_bytes()).hexdigest()==digest:
                ref["version"]=version
    return body,ref


def selection_skill():
    version = active_id(DATA, "selection")
    if not version:
        body,ref=skill(SELECTOR)
        home=DATA/"evaluation/runs/.versions"
        for row in reversed(read_json(home/"imports.json",{}).get("skills",[])):
            if row.get("note")=="工作台原生 Skill · "+SELECTOR:
                archived=archived_skill(DATA,row["id"],SELECTOR)
                if archived["skill_sha256"]==ref["sha256"]:
                    return body,dict(ref,version=row["id"])
        return body,ref
    saved = archived_skill(DATA, version, SELECTOR)
    return saved["instructions"], {"name": SELECTOR, "sha256": saved["skill_sha256"], "version": version}


def template_context(template):
    if template.get("pages") and not template.get("imagePage") and not template.get("pageContext"):
        from template_pages import planning_template
        template=planning_template(template)
    spec = template["renderSpec"]
    layers = {l["id"]: l for l in spec["layers"]}
    refs = {}
    for field, rule in template["replacementRules"].items():
        ids = [] if field=="note" and template.get("imagePage") else list(dict.fromkeys(LAYER_REF.findall(rule)))
        missing = [key for key in ids if key not in layers]
        require(not missing, "替换要求引用了已不存在的图层：" + "、".join(missing))
        refs[field] = ids
    return {**({"pages":template["pageContext"]} if template.get("pageContext") else {}),
            "templateId":template["id"], "revision":template.get("detailRevision"), "size":spec["size"],
            "source":spec["source"], "layers":spec["layers"], "reference":spec["note"],
            "rules":template["replacementRules"], "ruleLayerIds":refs}


def image_inputs(template, plan, customer):
    context = template_context(template)
    refs = [context["source"]]
    manifest = [{"role":"模板封面", "attachment":1}]
    edits = {o["id"]:o for o in plan["layers"] if o["action"] in ("text","recolor","replaceImage","remove")}
    needed = set(context["ruleLayerIds"].get("cover", [])) | set(edits)
    def add(ref, role, layer):
        if ref not in refs:
            refs.append(ref)
        manifest.append({"role":role, "layerId":layer, "attachment":refs.index(ref)+1})
    for layer in context["layers"]:
        key = layer["id"]
        if key in needed:
            add(layer["image"],"模板图层",key)
        if edits.get(key,{}).get("action") == "replaceImage":
            add(customer["assets"][key],"客户替换素材",key)
    return [image_path(ref) for ref in refs], manifest


def banned_words(customer):
    source = customer.get("facts",{}).get("禁用词",[])
    if isinstance(source,str):
        source = re.split(r"[\n,，、;；]+", source)
    return list(dict.fromkeys(s.strip() for s in source if isinstance(s,str) and s.strip()))


def normalized(value):
    return "".join(unicodedata.normalize("NFKC",value).casefold().split())


def word_hits(words, fields):
    matches = []
    for location, text in fields:
        value = normalized(text)
        for word in words:
            if normalized(word) in value:
                matches.append({"field":location,"word":word})
    return matches


# Commercial details of a reference note require evidence in this customer's profile.
OFFER = re.compile(
    r"(?:每[周天月节次])?[0-9零一二两三四五六七八九十半]+(?:[.．][0-9]+)?(?:个?小时|分钟|课时|元|折)"
    r"|(?:免费|预约|领取|限时)?试听|(?:长期|永久)有效|即日起"
    r"|20[0-9]{2}年?|[寒暑]春|(?:春季|秋季|暑期|寒假|暑假)(?:班|课(?:程)?)|(?:左下角|右下角|左上角|右上角)|(?:北大|清华)名师"
)


def profile_evidence(customer):
    facts = {k:v for k,v in customer.get("facts",{}).items()
             if k not in ("禁用词","配图尾页要求（一键复刻）")}
    return {"name":customer.get("name"), "product":customer.get("product"), "facts":facts}


def unsupported_offers(text, evidence):
    return list(dict.fromkeys(term for term in OFFER.findall(normalized(text)) if term not in evidence))


def note_fields(note):
    return [("标题",note["title"]),("正文",note["body"])]+[(f"标签 {i+1}",v) for i,v in enumerate(note["tags"])]


def cover_fields(plan, spec):
    ops = {o["id"]:o for o in plan["layers"]}
    for l in spec["layers"]:
        op = ops[l["id"]]
        if l["kind"]=="text" and op["action"]!="remove":
            yield l["id"], op["text"] if op["action"]=="text" else l["text"]


def ocr_sensitive_hits(words, lines, spec):
    """Keep the contributing OCR boxes so a generated text layer can be re-typeset."""
    hits=[]
    joined=""
    spans=[]
    for i,line in enumerate(lines):
        piece=normalized(line["text"])
        box=line.get("box")
        ids=[]
        if box and len(box)==4:
            x,y=(box[0]+box[2])/2,(box[1]+box[3])/2
            ids=[layer["id"] for layer in spec["layers"] if layer["kind"]=="text" and layer["replaceable"] and
                 layer["x"]<=x<=layer["x"]+layer["width"] and layer["y"]<=y<=layer["y"]+layer["height"]]
        spans.append((len(joined),len(joined)+len(piece),ids))
        joined+=piece
        for hit in word_hits(words,[(f"成图 OCR 第 {i+1} 行",piece)]):
            hits.append(dict(hit,layers=ids))
    for word in words:
        term=normalized(word)
        if not term:
            continue
        start=joined.find(term)
        while start>=0:
            end=start+len(term)
            overlap=[ids for l,r,ids in spans if l<end and r>start and r>l]
            if len(overlap)>1:
                hit=dict(field="成图 OCR 跨行",word=word,layers=sorted({key for ids in overlap for key in ids}))
                if hit not in hits:hits.append(hit)
            start=joined.find(term,start+1)
    return hits


def check_deliverable(words, note, image, spec, plan):
    report = {"words":words,"hits":[], "status":"无词表", "coverOCR":"未运行"}
    if not words:
        return report
    fields = note_fields(note)+list(cover_fields(plan,spec))
    try:
        lines, _ = ocr(image,spec["size"],"local")
        report["coverOCR"] = "已核验" if lines else "未识别到文字"
        report["hits"].extend(ocr_sensitive_hits(words,lines,spec))
    except Exception as err:
        report["coverOCR"] = "未完成"
        report["error"] = str(err)[:240]
    report["hits"].extend(word_hits(words,fields))
    report["status"] = "命中" if report["hits"] else ("未命中" if report["coverOCR"]=="已核验" else "待复核")
    return report
