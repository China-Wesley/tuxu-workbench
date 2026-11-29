"""Ordered image pages of a template. Existing templates use their cover fields as page one."""
import re

from layers import apply_layout
from layer_quality import page_proof
from store import get, require


REF=re.compile(r"[@＠](?:(?:P([1-9]\d*))\.)?(BG|L\d+)(?![a-zA-Z0-9_])")
PAGE_FIELDS=("analysisId","sourcePage","renderSpec","replacementRules","ruleSource","ruleConfigVersion","ruleSkill")


def pages(template):
    return template.get("pages") or [{k:template[k] for k in PAGE_FIELDS if k in template}]


def layer_key(index,key):
    return key if index==0 else f"P{index+1}.{key}"


def scoped_rule(rule,index):
    return REF.sub(lambda m:"@"+layer_key(int(m[1])-1 if m[1] else index,m[2]),rule)


def validate_references(ordered,note):
    keys={layer_key(i,l["id"]) for i,page in enumerate(ordered) for l in page["renderSpec"]["layers"]}
    for match in REF.finditer(note):
        key=layer_key(int(match[1])-1 if match[1] else 0,match[2])
        require(key in keys,"笔记替换要求引用了不存在的图层 "+match[0],422)
    for i,page in enumerate(ordered):
        local={l["id"] for l in page["renderSpec"]["layers"]}
        for match in REF.finditer(page["replacementRules"]["cover"]):
            require((not match[1] or int(match[1])==i+1) and match[2] in local,
                    f"第 {i+1} 页图片替换要求引用了本页之外的图层 "+match[0],422)


def edited_page(analysis,item,cover,note,defaults):
    spec=analysis["spec"]
    opts=item.get("layers")
    removed=item.get("deletedLayerIds",[])
    require(isinstance(opts,dict) and isinstance(removed,list) and all(isinstance(k,str) for k in removed),"图层编辑数据无效")
    removed=set(removed)
    require(not removed.intersection(opts) and set(opts)|removed=={l["id"] for l in spec["layers"]},
            "图层集合与分析快照不一致")
    for layer in spec["layers"]:
        key=layer["id"]
        if layer["kind"]=="background" or key in removed:continue
        o=opts[key]
        require(isinstance(o,dict),"图层设置无效")
        layer.update(replaceable=o.get("replaceable") is True,required=o.get("required") is True,
                     customerField=str(o.get("customerField",""))[:150],maxChars=int(o.get("maxChars",layer["maxChars"])),
                     maxLines=int(o.get("maxLines",layer.get("maxLines",1))))
        require(0<layer["maxChars"]<=500 and 0<layer["maxLines"]<=50,"图层字数或行数无效")
    source_issues=apply_layout(spec,opts,removed)
    proof=page_proof(spec)
    spec["layerQuality"]={k:proof[k] for k in ("version","blank","issues","correctedPixels")}
    if source_issues:
        spec["layerQuality"]["issues"]=[*proof["issues"],*(dict(i,reason="原位置 · "+i["reason"]) for i in source_issues)]
    return {"sourcePage":analysis["page"],"analysisId":analysis["id"],"renderSpec":spec,
            "replacementRules":{"cover":cover,"note":note},
            **{k:item.get(k,defaults.get(k)) for k in ("ruleSource","ruleSkill","ruleConfigVersion")}}


def save_pages(c,item,prev,evaluation_material):
    rules=item.get("replacementRules") or {}
    requested=item.get("pages",[item])
    require(isinstance(requested,list) and 1<=len(requested)<=30 and all(isinstance(p,dict) for p in requested),"请选择 1–30 个模板页")
    note=rules.get("note")
    require(isinstance(note,str) and note.strip() and len(note)<=6000,"请填写整篇笔记替换要求，限 6000 字")
    material=evaluation_material
    ordered=[]
    defaults=dict(ruleSource=item.get("ruleSource","手工编辑"),ruleSkill=item.get("ruleSkill",(prev or {}).get("ruleSkill")),
                  ruleConfigVersion=item.get("ruleConfigVersion"))
    for page in requested:
        analysis=get(c,"analyses",page.get("analysisId"))
        if material is None:material=get(c,"materials",analysis["materialId"])
        require(analysis["materialId"]==material["id"],"所有模板页须来自同一份素材",422)
        require("sourcePage" not in page or type(page["sourcePage"]) is int and page["sourcePage"]==analysis["page"],
                "模板页与原图分析回执不一致",422)
        cover=(page.get("replacementRules") or {}).get("cover",rules.get("cover"))
        require(isinstance(cover,str) and cover.strip() and len(cover)<=6000,"请填写每一页的图片替换要求，限 6000 字")
        ordered.append(edited_page(analysis,page,cover,note,defaults))
    if prev and prev.get("pages") and "pages" not in item:
        require(material["id"]==prev["materialId"],"编辑已有多页模板时须保留同一份素材",422)
        for old in prev["pages"][1:]:
            ordered.append(dict(old,replacementRules={**old["replacementRules"],"note":note}))
    require(len({page["sourcePage"] for page in ordered})==len(ordered),"同一张素材原图不能重复添加到模板",422)
    validate_references(ordered,note)
    return {**ordered[0],"pages":ordered,"materialId":material["id"],"sourceNoteId":material["noteId"],"sourceUrl":material["sourceUrl"]}


def planning_template(template):
    ordered=pages(template)
    if len(ordered)==1:
        rules=template["replacementRules"]
        if any("@P1." in r or "＠P1." in r for r in rules.values()):
            return dict(template,replacementRules={k:scoped_rule(r,0) for k,r in rules.items()})
        return template
    layers=[];context=[];instructions=[]
    for i,page in enumerate(ordered):
        spec=page["renderSpec"]
        ids=[layer_key(i,layer["id"]) for layer in spec["layers"]]
        layers.extend(dict(layer,id=key,page=i+1) for layer,key in zip(spec["layers"],ids))
        rule=scoped_rule(page["replacementRules"]["cover"],i)
        instructions.append(f"第 {i+1} 页：{rule}")
        context.append(dict(page=i+1,sourcePage=page["sourcePage"],size=spec["size"],source=spec["source"],layerIds=ids,imageRule=rule))
    shared=scoped_rule(template["replacementRules"]["note"],0)
    return {**template,"renderSpec":{**ordered[0]["renderSpec"],"layers":layers},
            "replacementRules":{"cover":"\n".join(instructions),"note":shared},"pageContext":context}


def image_page(template,page):
    return {**template,**page,"imagePage":True,"replacementRules":{"cover":REF.sub(lambda m:"@"+m[2],page["replacementRules"]["cover"]),
                                                "note":template["replacementRules"]["note"]}}


def page_plan(plan,page,index):
    lookup={op["id"]:op for op in plan["layers"]}
    operations=[]
    for layer in page["renderSpec"]["layers"]:
        key=layer_key(index,layer["id"])
        require(key in lookup,f"第 {index+1} 页备稿缺少图层 {layer['id']}",422)
        operations.append(dict(lookup[key],id=layer["id"]))
    return {**plan,"layers":operations}


def page_customer(customer,page,index):
    if not index:return customer
    assets=customer.get("assets") or {}
    return dict(customer,assets={l["id"]:assets[layer_key(index,l["id"])] for l in page["renderSpec"]["layers"]
                                 if layer_key(index,l["id"]) in assets})


def checked_pages(reports):
    if len(reports)==1:return reports[0]
    statuses={r["status"] for r in reports}
    status=next(s for s in ("命中","待复核","未命中","无词表") if s in statuses)
    hits=[dict(hit,page=i+1,field=f"第 {i+1} 页 · "+hit["field"]) for i,r in enumerate(reports) for hit in r["hits"]]
    return {"words":reports[0]["words"],"hits":hits,"status":status,
            "coverOCR":"全部已核验" if all(r["coverOCR"]=="已核验" for r in reports) else "逐页见核验结果",
            "pages":[{"page":i+1,"status":r["status"],"coverOCR":r["coverOCR"]} for i,r in enumerate(reports)]}


def assembled_result(items):
    result=dict(items[0],images=[p["image"] for p in items],pages=items)
    if len(items)==1:return result
    for field,id_key in (("checks","id"),("missing","id"),("layoutIssues","field")):
        result[field]=[dict(row,**{id_key:layer_key(i,row[id_key])},page=i+1)
                       for i,page in enumerate(items) for row in page.get(field,[])]
    for field in ("typesetLayers","displayLayers"):
        result[field]=[layer_key(i,k) for i,page in enumerate(items) for k in page.get(field,[])]
    result["outsideChangedPixels"]=sum(p.get("outsideChangedPixels",0) for p in items)
    result["sensitiveCheck"]=checked_pages([page["sensitiveCheck"] for page in items])
    return result
