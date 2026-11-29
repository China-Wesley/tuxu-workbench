"""Run production drafting against isolated model responses."""
import copy
import json
import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))


def run():
    import workflow as w
    from store import Problem

    def layer(key,text,limit=15,replaceable=True,field=""):
        return dict(id=key,kind="text",text=text,maxChars=limit,maxLines=1,replaceable=replaceable,
                    required=False,customerField=field)
    spec=dict(layers=[layer("L01","函数最大值"),layer("L02","专题",5,field="专题"),layer("L03","固定文字",3,False)],
              size=[100,120],source="original",note={"title":"模板原题","body":"模板原文"})
    template=dict(id="template",name="数学",renderSpec=spec,replacementRules=dict(cover="替换 @L01",note="使用档案"))
    customer=dict(category="教育",sub="高中/数学",facts={"禁用词":["最"],"必含词":["函数"],"专题":"单调性：比较函数变化情况"})
    draw=dict(customer=customer,brief="函数取值",productionSettings=dict(instructions="测试 Skill",provider="bailian",model="stub"))
    draw["knowledge"]={w.RENDERER:[dict(id="test-copy",revision="r1",body="先写可核对的结论")]}
    initial=dict(note={"title":"函数例题","body":"分析函数的最小值。","tags":["单调性"]},warnings=[],
                 layers=[dict(id="L01",action="keep"),dict(id="L02",action="text",text="专题")])
    def job():
        return dict(id="seed",sessionId="session",template=copy.deepcopy(template),directive={"focus":"高中数学"})

    def execute(j,adapter):
        progress=[]
        def save(x,status):progress.append(x.get("progress",""))
        with patch.object(w,"qwen",side_effect=adapter),patch.object(w,"save_job",side_effect=save):
            result=w.draft(j,draw,[])
        return result,progress

    requests=[]
    def corrections(prompt,payload,**opts):
        assert payload["参考知识"]==draw["knowledge"][w.RENDERER]
        requests.append(payload)
        if "focus" in payload:return copy.deepcopy(initial),"first-receipt"
        if "fields" in payload:
            assert set(payload["fields"])<={"L01","L02","body"}
            # Two invalid patches: do not replace good title/tags or start a fresh draft.
            return {"title":"恶意改写标题","L01":"函数最大值","L02":"错误的超长标题文本","body":"函数最小值。"},"repair"
        return {"ok":True,"issues":[]},"audit"
    first=job()
    plan,progress=execute(first,corrections)
    assert sum("focus" in r for r in requests)==1
    assert [p["text"] for p in plan["layers"] if p["action"]=="text"]==["函数可取到的上界","单调性"]
    assert plan["note"]=={"title":"函数例题","body":"分析函数可取到的下界。","tags":["单调性"]}
    assert plan["audit"]["ok"] and not plan["reviewIssues"] and plan["receipt"]=="first-receipt"
    assert 1<=len(plan["copyRevisions"])<=2 and all(not r["pending"] for r in plan["copyRevisions"][-1:])
    assert any("已通过" in s for s in progress) and "draftCheckpoint" not in first

    second=job();second["template"]["renderSpec"]["layers"][2]["text"]="最优"
    draw["customer"]["facts"]["必含词"]=["函数","最优"]
    count=0
    def localized(prompt,payload,**opts):
        nonlocal count
        if "focus" in payload:
            v=copy.deepcopy(initial)
            v["note"]["body"]="先辨析题意";v["layers"][0]=dict(id="L01",action="text",text="取值范围")
            return v,"r2"
        if "fields" in payload:
            if "L02" in payload["fields"]:return {"L02":"单调性"},"p"
            assert set(payload["fields"])=={"body"}
            return {"body":"先辨析函数的定义域。","title":"不该修改"},"p"
        count+=1
        return ({"ok":False,"issues":[{"field":"note.body","reason":"需限定讨论范围"}]} if count==1 else {"ok":True,"issues":[]}),"audit"
    plan,progress=execute(second,localized)
    assert plan["note"]["body"]=="先辨析函数的定义域。" and plan["note"]["title"]=="函数例题"
    assert {i["field"] for i in plan["reviewIssues"]}=={"必含词","L03"} and plan["audit"]["ok"] is False
    assert plan["layers"][2]["action"]=="keep" and any("禁用词" in i["reason"] for i in plan["reviewIssues"])

    third=job()
    calls=[]
    def outage(prompt,payload,**opts):
        calls.append(payload)
        if "focus" in payload:return copy.deepcopy(initial),"r3"
        raise Problem("模型暂不可用",503)
    try:execute(third,outage);raise AssertionError("provider failure swallowed")
    except Problem as e:assert e.status==503
    assert third["draftCheckpoint"]["receipt"]=="r3" and not third["draftCheckpoint"]["revisions"]
    draw["customer"]["facts"]["必含词"]=["函数"]
    resumed,_=execute(third,corrections)
    assert resumed["receipt"]=="r3" and sum("focus" in r for r in requests)==1

    fourth=job()
    draw["customer"]["facts"]["必含词"]=[]
    def refusal(prompt,payload,**opts):
        if "focus" in payload:
            v=copy.deepcopy(initial);v["note"]["body"]="稳定正文"
            return v,"r4"
        if "fields" in payload:return {},"p"
        return {"ok":False,"issues":[{"field":"title","reason":"尚待确认"}]},"a"
    plan,_=execute(fourth,refusal)
    assert len(plan["copyRevisions"])==4 and plan["note"]["body"]=="稳定正文"
    assert not plan["audit"]["ok"] and plan["reviewIssues"]==[{"field":"title","reason":"尚待确认"}]
    fifth=job()
    fifth["template"]["renderSpec"]["layers"].append(layer("L04","档案介绍",field="未填写的介绍"))
    draw["brief"]="标题不超过四个字，正文控制在 6 至 12 字；标签选学科。"
    draw["customer"]["facts"]["专题"]="单调性"
    edits=[]
    audits=0
    def aliases(prompt,payload,**opts):
        nonlocal audits
        if "focus" in payload:
            v=copy.deepcopy(initial)
            v["note"].update(title="这是一篇较长标题",body="讨论函数取值边界。")
            v["layers"][0]=dict(id="L01",action="text",text="函数")
            return v,"r5"
        assert payload["brief"]==draw["brief"]
        if "fields" in payload:
            edits.append(set(payload["fields"]))
            if "title" in payload["fields"]:
                assert payload["fields"]["title"]["maxChars"]==4
                return {"title":"函数取值"},"r"
            return {"L01":"定义域","L02":"单调区间","tag-0":"数学","body":"讨论函数定义域。","L04":"无凭据介绍"},"r"
        audits+=1
        issues=[dict(field="layers[L04]",reason="介绍未填")]
        if audits==1:
            issues += [dict(field=f,reason="需明确范围") for f in ("layers.L01","layers[L02]","note.tags[0]","note.body")]
        return {"ok":False,"issues":issues},"a"
    plan,_=execute(fifth,aliases)
    assert edits==[{"title"},{"L01","L02","tag-0","body"}]
    assert plan["reviewIssues"]==[{"field":"L04","reason":"介绍未填"}]
    assert plan["note"]["title"]=="函数取值" and plan["layers"][-1]["action"]=="needsInfo"
    from copy_revision import brief_limits
    assert brief_limits("请写一条标题和一篇正文")=={}
    assert brief_limits("标题 18 字以内，正文不少于一百二十字")=={"title":{"maxChars":18},"body":{"minChars":120}}
    reuse=job()
    draw["brief"]="写一份函数解题笔记。"
    customer["facts"].update({"禁用词":["最","课前"],"必含词":["函数","定义域"],"服务说明":"每次课前做学情反馈"})
    old_note={"title":"函数例题","body":"已确认的开头。例题 y=(x−2)^2 的最小值是 0。讨论最值逻辑。每次课前做学情反馈。","tags":["定义域"]}
    old_layers=[dict(id="L01",action="text",text="函数"),
                dict(id="L02",action="remove",proposedText="范围",reason="图层文案待复核：旧长度原因"),dict(id="L03",action="keep")]
    old_plan=dict(note=old_note,layers=old_layers,audit={"ok":False},receipt="original-generation",warnings=["正文：旧原因","保持原版"],
                  reviewIssues=[{"field":"body","reason":"旧原因"}],copyRevisions=[{"round":i,"fields":["body"],"passed":[],"pending":["body"]} for i in range(1,5)])
    reuse.update(plan=copy.deepcopy(old_plan),recheckCopy=True)
    def audit_pass(prompt,payload,**opts):
        assert "plan" in payload and payload["requiredWordCheck"]["missing"]==[]
        assert set(payload["plan"])=={"note","layers"} and not any("reason" in op for op in payload["plan"]["layers"])
        assert "必含词" not in payload["verifiedCustomerFacts"]["facts"]
        return {"ok":False,"issues":[{"field":"note.title","reason":"标题没有出现必含词定义域"},
                                      {"field":"note.tags[0]","reason":"标签缺少必含词函数"},
                                      {"field":"layers.L01","reason":"该层已符合 brief，无需修改"}]},"a"
    recovered,_=execute(reuse,audit_pass)
    assert recovered["audit"]["ok"] and recovered["receipt"]=="original-generation"
    assert recovered["layers"][1]["text"]=="范围" and recovered["copyRevisions"][-1]["round"]==5
    assert "y=(x−2)^2 可取到的下界是 0" in recovered["note"]["body"]
    assert "每次上课之前做学情反馈" in recovered["note"]["body"] and "判断取值边界及能否取到的思路" in recovered["note"]["body"]
    assert recovered["warnings"]==["保持原版"] and "recheckCopy" not in reuse
    reuse.update(plan=copy.deepcopy(old_plan),imageReceipt={"image":"frozen"},result={"image":"frozen"})
    baseline=copy.deepcopy(reuse)
    with patch.object(w,"qwen",side_effect=audit_pass),patch.object(w,"record_event"),patch.object(w,"save_job",side_effect=AssertionError):
        note_only=w.revise_existing_note(reuse,draw)
    assert reuse==baseline and note_only["layers"]==old_layers and note_only["note"]==recovered["note"]
    from copy_revision import DraftReview
    probe=copy.deepcopy(recovered)
    probe["note"]["body"]="开头不动。y=(x−2)^2 的最小值与最值逻辑要分开。每次课前做学情反馈。提供免费试听。"
    rev=DraftReview(probe,template,customer,customer["facts"]["必含词"],draw["brief"])
    def patch_sentences(task,prompt,data):
        assert set(data["fields"])=={"body#2","body#3","body#4"}
        return {"body#2":"y=(x−2)^2 可取到的下界与最值逻辑要分开。","body#3":"每次上课之前做学情反馈。",
                "body#4":"提供试听。","body":"不应替换正常原文"},"r"
    rev.repair(rev.problems(),patch_sentences)
    text=probe["note"]["body"]
    assert text.startswith("开头不动。y=(x−2)^2 可取到的下界与最值逻辑") and "上课之前" in text
    assert "最" in rev.problems()["body"]["matched"] and "unsupported" in rev.problems()["body"]
    rev.try_local(rev.problems())
    assert "matched" not in rev.problems()["body"] and "unsupported" in rev.problems()["body"]
    print("通过首稿定向修订、数学取值与短标题、保持已过字段、必含/禁用冲突及锁定图层、事实审查定位、超过三次普通退回交付待复核、服务中断后复用首稿。")


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as root:
        os.environ["TUXU_DATA_DIR"]=root
        run()
