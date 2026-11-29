"""Field-level checks and repairs for an existing production draft."""
import re
import unicodedata
from collections import Counter

from production import banned_words, normalized, profile_evidence, unsupported_offers, word_hits
from store import dump


def label(key):
    if key.startswith("tag-") and key[4:].isdigit():
        return "标签 "+str(int(key[4:])+1)
    return {"title":"标题","body":"正文"}.get(key,key)


def targets(plan):
    note=plan["note"]
    fields={"title":(note,"title"),"body":(note,"body")}
    fields.update({"tag-"+str(i):(note["tags"],i) for i in range(len(note["tags"]))})
    fields.update({op["id"]:(op,"text") for op in plan["layers"] if op["action"]=="text"})
    return fields


def brief_limits(brief):
    """Extract explicit note lengths. Other brief instructions remain available to the reviewer."""
    numbers=r"[零〇一二两三四五六七八九十百千万\d]+"
    pattern=(r"(标题[、和与及]正文|正文[、和与及]标题|标题|正文)(?:的)?(?:字数|长度|文案)?[\s:：]*"
             r"(?:(?:请|要|均|各|都|需|要求|控制|保持|限定|限制|必须|严格|为|在)\s*)*"
             r"(不(?:得|要)?超过|至多|最多|至少|不少于|不低于|恰好|正好)?\s*("+numbers+r")"
             r"(?:\s*[~～至到\-—]\s*("+numbers+r"))?\s*(?:个)?字(以内|以下|内|以上|左右)?")
    def number(value):
        if value.isdecimal():return int(value)
        digits=dict(zip("零一二三四五六七八九",range(10)),〇=0,两=2)
        units={"十":10,"百":100,"千":1000,"万":10000}
        total=part=digit=0
        for char in value:
            if char in units:
                if char=="万":total+=(part+digit or 1)*units[char];part=0
                else:part+=(digit or 1)*units[char]
                digit=0
            else:digit=10*digit+(int(char) if char.isdecimal() else digits[char])
        return total+part+digit
    limits={}
    for m in re.finditer(pattern,unicodedata.normalize("NFKC",brief)):
        fields,modifier,low,high,suffix=m.groups()
        if suffix=="左右":continue
        n=number(low)
        if high:limit={"minChars":n,"maxChars":number(high)}
        elif modifier in ("至少","不少于","不低于") or suffix=="以上":limit={"minChars":n}
        elif modifier in ("恰好","正好"):limit={"minChars":n,"maxChars":n}
        else:limit={"maxChars":n}
        for word,key in (("标题","title"),("正文","body")):
            if word in fields:limits.setdefault(key,{}).update(limit)
    return limits


def rules(value,layer,words,evidence):
    issues={}
    if not isinstance(value,str) or not value.strip():
        issues["empty"]=True
        return issues
    if layer:
        lines=value.replace("\r\n","\n").replace("\r","\n").split("\n")
        size=len("".join(lines))
        if (size<layer.get("minChars",0) or size>layer.get("maxChars",float("inf"))
                or len(lines)>layer.get("maxLines",float("inf"))):
            issues.update({k:layer[k] for k in ("minChars","maxChars","maxLines") if k in layer})
    hits=word_hits(words,[("",value)])
    if hits:
        issues["matched"]=[hit["word"] for hit in hits]
    offers=unsupported_offers(value,evidence)
    if offers:
        issues["unsupported"]=offers
    return issues


def reason(issue):
    parts=[]
    if issue.get("empty"):parts.append("缺少文案")
    if "matched" in issue:parts.append("命中禁用词 "+"/".join(issue["matched"]))
    if "unsupported" in issue:parts.append("档案未确认 "+"/".join(issue["unsupported"]))
    if "minChars" in issue:parts.append(f"至少 {issue['minChars']} 字")
    if "maxChars" in issue:parts.append(f"上限 {issue['maxChars']} 字")
    if "maxLines" in issue:parts.append(f"最多 {issue['maxLines']} 行")
    if "required" in issue:parts.append("缺少必含词 "+"/".join(issue["required"]))
    if "audit" in issue:parts.append(issue["audit"])
    return "；".join(parts)


def clean_plan(plan):
    return {"note":{k:plan["note"][k] for k in ("title","body","tags")},
            "layers":[{k:op[k] for k in ("id","action","text") if k in op} for op in plan["layers"]]}


def sentences(text):
    return list(re.finditer(r"[^。！？!?；;\n]+[。！？!?；;]*",text))


def math_copy(text,math_context):
    if not math_context:return text
    def rewrite(match):
        clause=match[0]
        if not re.search(r"函数|数列|定义域|值域|取值|区间|二次式|抛物线|方程|不等式|最值逻辑|[xyfg]\s*[=＝]",clause):
            return clause
        clause=re.sub(r"(函数|数列|二次式)的(?=最[大小]值)",r"\1",clause)
        clause=re.sub(r"([\d²³)])\s*的(?=最[大小]值)",r"\1 ",clause)
        clause=re.sub(r"最(小|大)值(?!点|定理|原理|算法|法则)",lambda m:"可取到的"+("下界" if m[1]=="小" else "上界"),clause)
        return clause.replace("最值逻辑","判断取值边界及能否取到的思路")
    return re.sub(r"[^。！？!?；;\n]+",rewrite,text)


class DraftReview:
    def __init__(self,plan,template,customer,required,brief,note_only=False):
        self.plan=plan
        self.layers={layer["id"]:layer for layer in template["renderSpec"]["layers"]}
        self.template_rules=template["replacementRules"]
        self.brief=brief
        self.limits={**self.layers,**brief_limits(brief)}
        self.facts=profile_evidence(customer)
        self.facts["facts"].pop("必含词",None)
        self.evidence=normalized(dump(self.facts))
        self.words=banned_words(customer)
        self.required=required
        self.note_only=note_only
        self.category=customer.get("sub","").split("/")[-1].strip() or customer.get("category","")
        for op in plan["layers"]:
            layer=self.layers[op["id"]]
            original=layer.get("text","")
            if (not note_only and op["action"]=="keep" and layer["replaceable"] and layer["kind"]=="text"
                    and rules(original,None,self.words,self.evidence)):
                op.update(action="text",text=original,reason="原文字段需修订")
        self.fields=targets(plan)
        if note_only:
            for k in self.layers:self.fields.pop(k,None)

    def accept(self,key,old,new,*,audit=False):
        if not isinstance(new,str) or not new.strip() or new==old:return False
        limits=self.limits.get(key) or {}
        def defects(text):
            text=text if isinstance(text,str) else ""
            value=normalized(text)
            counts=Counter()
            for word in self.words:
                freq=value.count(normalized(word))
                if freq:counts["禁词",word]=freq
            for term in unsupported_offers(text,self.evidence):
                counts["未确认",term]=value.count(term)
            if key not in self.layers:
                others=[v for k,(box,i) in targets(self.plan).items() if k!=key and k not in self.layers
                        for v in [box[i]] if isinstance(v,str)]
                for word in self.required:
                    if not word_hits(self.words,[("",word)]) and normalized(word) not in value and not any(normalized(word) in normalized(v) for v in others):
                        counts["缺词",word]=1
            lines=text.replace("\r\n","\n").replace("\r","\n").split("\n")
            size=len("".join(lines))
            for k,n in (("缺文案",int(not text.strip())),("字数不足",limits.get("minChars",0)-size),
                        ("超字数",size-limits.get("maxChars",size)),("超行数",len(lines)-limits.get("maxLines",len(lines)))):
                if n>0:counts[k]=n
            return counts
        before,after=defects(old),defects(new)
        return not after or ((before!=after or audit) and all(n<=before[k] for k,n in after.items()))

    def enable_layer_repair(self,issues):
        if self.note_only:return
        for op in self.plan["layers"]:
            key=op["id"]
            layer=self.layers[key]
            if key in issues and op["action"]=="keep" and layer["replaceable"] and layer["kind"]=="text":
                op.update(action="text",text=layer.get("text",""),reason="审稿要求修订原文")
                self.fields[key]=(op,"text")

    def problems(self):
        issues={}
        for key,(container,index) in self.fields.items():
            issue=rules(container[index],self.limits.get(key),self.words,self.evidence)
            if issue:issues[key]=issue
        # Noneditable text can still be visible in the final artwork.
        for op in self.plan["layers"]:
            key=op["id"]
            layer=self.layers[key]
            if layer["kind"]=="text" and op["action"] not in ("text","remove"):
                hits=rules(layer.get("text",""),None,self.words,self.evidence)
                hits.pop("empty",None)
                if hits:issues[key]=hits
        note=self.plan["note"]
        texts=[normalized(s) for s in [note["title"],note["body"],*note["tags"]] if isinstance(s,str)]
        missing=[w for w in self.required if not any(normalized(w) in text for text in texts)]
        compatible=[w for w in missing if not word_hits(self.words,[("",w)])]
        if compatible:issues.setdefault("body",{})["required"]=compatible
        conflicts=[w for w in self.required if word_hits(self.words,[("",w)])]
        if conflicts:issues["必含词"]={"audit":"必含词与禁用词冲突："+"/".join(conflicts)}
        return issues

    def audit(self,ask,unlocated=""):
        prompt=('仅报告能指明原文和依据的客户事实错误、虚构承诺、明确规则矛盾，或确有错误的数学推理。'
                '正常的教学解题例子与中性学习方法不属于服务效果承诺。措辞与风格偏好、可选优化建议、已符合要求的项不得列入 issues。'
                '必含词由本机按标题、正文、全部标签的并集校验。若 missing 为空，不要求每个标题或每条标签再次涵盖它们；'
                '只有 brief 或 rules 明文规定了特定字段位置时才核对该位置。原模板、字段理由和检查元数据均不是客户事实。'
                '逐项指出确有问题的字段与冲突依据；field 必须取 fieldKeys 中原键，标题 title、正文 body、标签 tag-0 起、图层用原 ID。'
                '核对 brief 中明确提出的标题/正文篇幅，未指定时不自行添加平台字数限制。'
                '无法定位时用 稿件。按 {"ok":false,"issues":[{"field":"body","reason":"具体问题及依据"}]} 输出，全部通过用 {"ok":true,"issues":[]}。')
        keys=list(dict.fromkeys([*self.fields,*self.layers]))
        missing=self.problems().get("body",{}).get("required",[])
        data=dict(brief=self.brief,verifiedCustomerFacts=self.facts,rules=self.template_rules,fieldKeys=keys,plan=clean_plan(self.plan),
                  requiredWordCheck={"scope":"整篇笔记（标题、正文、全部标签合并）","required":self.required,"missing":missing})
        if unlocated:data["需要定位到字段的问题"]=unlocated
        audit,_=ask("audit",prompt,data)
        if not isinstance(audit,dict):
            return {"稿件":{"audit":"事实审查回执格式无效"}}
        if audit.get("ok") is True and not audit.get("issues"):
            return {}
        problems={};dismissed=False
        explicit=self.brief+"\n"+str(self.template_rules.get("note",""))
        for item in audit.get("issues",[]) if isinstance(audit.get("issues"),list) else []:
            if isinstance(item,dict):
                key=str(item.get("field") or item.get("id") or "")
                detail=str(item.get("reason") or item.get("issue") or item.get("description") or "该字段需复核")
            elif isinstance(item,str):
                key,detail="",item
            else:continue
            aliases={label(k):k for k in keys}
            for layer_key in self.layers:
                aliases.update({f"layers.{layer_key}":layer_key,f"layers[{layer_key}]":layer_key})
            aliases.update({"note.title":"title","note.body":"body"})
            key=aliases.get(key,key)
            # Ignore an acknowledged pass and an already satisfied article-wide requirement.
            if (re.search("符合|满足|已覆盖|无需(?:修改|修订)|未发现问题",detail)
                    and not re.search("不符合|不满足|未满足|未覆盖|但是|然而|但|不过|虚构|未确认|错误|违反|不一致|缺少|漏写|夸大|不实|无依据|无证据|未证实|误导|保证效果",detail)):
                dismissed=True;continue
            words=[w for w in self.required if w in detail]
            missing_claim=re.search(r"未(?:明确)?(?:出现|覆盖|包含|提及|体现|使用|写|含)|没(?:有)?(?:出现|包含|写|提)|缺少|缺失|应(?:包含|覆盖|含有)|需(?:包含|含有|含)",detail)
            scope="标题" if key in ("title","标题","note.title") else "正文" if key in ("body","正文","note.body") else "标签"
            placement=re.search(scope+r"(?:中)?[^。，！？；\n]{0,12}(?:须|必|需|应|要)[^。，！？；\n]{0,12}(?:出现|覆盖|含|写|提及)",explicit)
            if (not missing and missing_claim and ("必含" in detail or words) and not placement
                    and not re.search("虚构|承诺|事实不符|与.*矛盾|但|侵权|禁用词",detail)):
                dismissed=True;continue
            if key not in keys:
                layer=re.fullmatch(r"(?:layers?|图层)(?:\.|\[|\s)*['\"]?(BG|L\d+|\d+)['\"]?\]?(?:\.(?:text|action|reason))?",key,re.I)
                tag=re.fullmatch(r"(?:note\.)?tags?(?:\.|\[)(\d+)\]?",key,re.I)
                if layer:
                    part=layer[1].upper()
                    layers=list(self.layers)
                    key=layers[int(part)] if part.isdigit() and int(part)<len(layers) else part
                if tag:key="tag-"+tag[1]
                if key in ("note.tags","tags","标签"):
                    for k in self.fields:
                        if k.startswith("tag-"):problems[k]={"audit":detail[:500]}
                    continue
            if key not in keys:
                key=next((k for k in keys if re.search(r"(?<![\w-])"+re.escape(k)+r"(?![\w-])",detail,re.ASCII)
                          or label(k) in detail and label(k)!=k),"稿件")
            other=problems.get(key,{}).get("audit","")
            problems[key]={"audit":(other+"；"+detail if other else detail)[:500]}
        return problems if problems or dismissed else {"稿件":{"audit":"事实审查尚未确认通过"}}

    def repair(self,issues,ask):
        request={};parts={}
        for key,issue in issues.items():
            if key not in self.fields:continue
            container,index=self.fields[key]
            if key=="body" and set(issue)<= {"matched","unsupported"}:
                pieces=sentences(container[index])
                bad=[(i,m,rules(m[0],None,self.words,self.evidence)) for i,m in enumerate(pieces) if m[0].strip()]
                covered={word for _,_,p in bad for words in p.values() for word in words}
                expected={word for words in issue.values() for word in words}
                if len(pieces)>1 and expected<=covered:
                    for i,m,flags in bad:
                        if not flags:continue
                        ref="body#"+str(i+1)
                        request[ref]=dict(text=m[0],**flags)
                        parts[ref]=(key,m.start(),m.end())
                    continue
            request[key]=dict(text=container[index],**issue)
            layer=self.layers.get(key)
            if layer:
                request[key].update(maxChars=layer["maxChars"],maxLines=layer["maxLines"],role=layer.get("text",""),
                                    customerField=layer.get("customerField",""))
        prompt=('仅改写 fields 中的字段。保留肯定/否定、限定范围、数字、量词和档案事实。客户事实只能取自 verifiedFacts。'
                '上图文字改为能独立读懂的短语，符合 maxChars、maxLines；按中文字符计数，含标点、数字和字母。'
                '避开全部禁用词。数学里的极值、上界和可取到的上界有不同含义；改写时保留是否能取到或改问同一问题。'
                '优先保留原稿中已有的必含词，只需补入 required 指明的缺词。删去无依据承诺，避免新增卖点。'
                'body#N 表示正文中唯一需要替换的第 N 句；只返回该句，保留标点、方程、成立条件和档案已确认的服务。'
                '只返回 {"字段键":"新文字"}。')
        required=[w for w in self.required if not word_hits(self.words,[("",w)])]
        result,_=ask("repair-copy",prompt,dict(brief=self.brief,fields=request,sensitiveWords=self.words,requiredWords=required,
                                               verifiedFacts=self.facts,rules=self.template_rules))
        if not isinstance(result,dict):return
        # Independent replacements keep all approved fields, even if the response includes extras.
        for ref in reversed(request):
            value=result.get(ref)
            if not isinstance(value,str) or not value.strip():continue
            key=parts.get(ref,(ref,))[0]
            container,index=self.fields[key]
            old=container[index]
            if ref in parts:
                _,start,end=parts[ref]
                if not request[ref].get("unsupported"):
                    equations=re.findall(r"[a-zA-Z](?:\([xy]\))?\s*[=＝]\s*[a-zA-Z0-9()²³^+*/−×÷.\-]+",old[start:end])
                    if any(normalized(eq) not in normalized(value) for eq in equations):continue
                value=old[:start]+value.strip()+old[end:]
            if self.accept(key,old,value,audit="audit" in issues[key]):
                container[index]=value

    def try_local(self,issues):
        # Shorten headings only using text already present in that field. Keep numerical constraints and negation together.
        for key,issue in issues.items():
            if key not in self.fields:continue
            container,index=self.fields[key]
            text=container[index]
            layer=self.layers.get(key)
            variants=[]
            if not isinstance(text,str) or not text.strip():
                if key=="title":
                    variants=re.split(r"[。！？\n]",self.plan["note"]["body"],maxsplit=1)[:1]
                elif key=="body":
                    facts=self.facts["facts"]
                    variants=[facts.get(k) for k in ("产品介绍","课程介绍","服务介绍","产品描述")]+[self.facts["product"]]
                elif key.startswith("tag-"):
                    variants=[self.category]
                for variant in variants:
                    if isinstance(variant,str) and not rules(variant,self.limits.get(key),self.words,self.evidence):
                        container[index]=variant.strip()
                        break
                continue
            if "最" in issue.get("matched",[]):
                math_context=re.search(r"数学|函数|数列|定义域|取值|闭区间|二次式|抛物线|[xyfg]\s*[=＝]",self.category+" "+text)
                revised=math_copy(text,math_context)
                if self.accept(key,text,revised):
                    container[index]=text=revised
            if "课前" in issue.get("matched",[]):
                revised=re.sub(r"上?课前","上课之前",text)
                if self.accept(key,text,revised):
                    container[index]=text=revised
            if layer and "maxChars" in issue:
                compact=re.sub(r"(?<=[\u4e00-\u9fff])\s+(?=[\u4e00-\u9fff])","",text).replace("\n"," ").strip()
                variants.append(compact.rstrip("。！；，"))
                if not re.search(r"[\d不未非无否仅只≠<>≤≥=]",text):
                    heading=re.split(r"[：:]",text,maxsplit=1)
                    if len(heading)==2 and len(heading[0].strip())>=2:
                        variants.append(heading[0].strip())
                    variants.extend(tag.lstrip("#") for tag in self.plan["note"]["tags"]
                                    if isinstance(tag,str) and len(tag.lstrip("#"))>=2 and tag.lstrip("#") in text)
                fact=self.facts["facts"].get(layer.get("customerField"))
                if isinstance(fact,str):
                    heading=re.split(r"[：:]",fact,maxsplit=1)
                    if len(heading)==2 and len(heading[0].strip())>=2:
                        variants.append(heading[0].strip())
            for variant in variants:
                if self.accept(key,text,variant.strip()):
                    container[index]=variant.strip()
                    break

    def retain_required_tags(self):
        missing=self.problems().get("body",{}).get("required",[])
        for word in missing:
            if not rules(word,None,self.words,self.evidence):
                self.plan["note"]["tags"].append(word)
        self.fields=targets(self.plan)
        if self.note_only:
            for k in self.layers:self.fields.pop(k,None)
