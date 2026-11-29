"""Snapshot real paired evaluation rows and exercise multi-version publication in an isolated store."""
import json
import os
import shutil
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

CONSOLE = Path(__file__).resolve().parents[1]
HOST = CONSOLE.parents[1]
sys.path[:0] = [str(CONSOLE),str(HOST/"server")]


def check(data):
    import attribution as attr
    import eval_pairs
    import versions
    from common import Problem, read
    from store import db, dump, init, now, put, png
    from PIL import Image

    init()
    runs=data/"evaluation/runs"
    vault=data/"evaluation/vault"
    shutil.copytree(HOST/"evaluation/xhs-knowledge",vault,ignore=shutil.ignore_patterns(".agents",".vendor"))
    recall=attr.content_knowledge.snapshot(data,{}, "封面模板试读")
    assert set(recall)==set(attr.content_knowledge.STAGE_CARDS) and all(recall.values())
    knowledge_card=recall["tuxu-select-template"][0]
    path=next((vault/"wiki/xhs").rglob(knowledge_card["id"]+".md"))
    families=["tuxu-select-template","tuxu-render-note"]
    parents=[versions.register_skill(runs,HOST/".agents/skills"/name) for name in families]
    original=[versions.content(runs,"skills",key) for key in parents]
    refs=[dict(name=name,sha256=attr.sha(text.encode()),version=key) for name,key,text in zip(families,parents,original)]
    # Exercise resolution by hash for an actually used builtin, without using the latest Skill by name.
    refs[0].pop("version")
    case=dict(id="case",type="content",title="数学练习",brief="列清每一道练习的条件",
              created=now(),customer=dict(name="课程",category="教育",sub="高中",facts={"服务":"两次练习"}))
    covers=[png(Image.new("RGB",(20,16),color)) for color in ["red","blue"]]
    with db(True) as c:
        put(c,eval_pairs.CASES,case)
        for key in ["paired-1","paired-2","pending"]:
            specs={label:dict(role=role,snapshots={},renderConfig={}) for label,role in zip("AB",("experiment","control"))}
            put(c,eval_pairs.SPECS,dict(id=key,arms=specs))
            run=dict(id=key,case_id=case["id"],type="content",mode="paired",created=now(),title=case["title"],arms={})
            for label,cover in zip("AB",covers):
                jid=key+"-"+label
                card=dict(id=jid,sessionId=jid,drawId=jid,skills=refs,status="review",updated=now(),
                          plan=dict(note=dict(title=label+"方案",body="说明练习过程",tags=["数学"])),
                          result=dict(image=cover,checks=[]))
                put(c,"draws",dict(id=jid,knowledge=recall))
                c.execute("INSERT INTO jobs VALUES(?,?,?,?,?)",(jid,jid,"review",dump(card),now()))
                run["arms"][label]=dict(stage="tracking",jobIds=[jid],sessionId=jid,drawId=jid,events=[])
            put(c,eval_pairs.RUNS,run)
            if key!="pending":
                eval_pairs.review(c,run,dict(choice="A",note="B 的条件不明确",fieldChoices={"title":"B"}))

    class App:
        def __init__(self):
            self.runs=runs
        def schedule(self,_,func,*args):
            func(*args)
    app=App()
    def api(method,parts,body=None):
        return attr.api(app,data,method,parts,body or {})
    assert len(api("GET",["state"])["records"])==2
    try:
        api("POST",["jobs"],dict(runIds=["pending"]))
        raise AssertionError("unreviewed submission accepted")
    except Problem as exc:assert exc.status==409
    expected=[]
    for key,text in zip(parents,original):
        first_paragraph=next(s for s in text.split("---\n",2)[2].splitlines() if s.strip() and not s.startswith("#"))
        expected.append(dict(parent=key,records=["paired-1","paired-2"],finding="模板条件应明确",evidence="运营指出 B 漏掉条件",
                             before=first_paragraph,after=first_paragraph+"逐项核对适用条件。"))
    def model(_,log,prompt,images,schema,no_tools):
        assert no_tools and len(images)==2 and "B 的条件不明确" in prompt
        assert '"role": "experiment"' in prompt and '"fieldChoices": {"title": "B"}' in prompt
        assert knowledge_card["revision"] in prompt and "knowledgeChanges" in schema["properties"]
        proposed=dict(id=knowledge_card["id"],title=knowledge_card["title"],stage=knowledge_card["stage"],tags=[],action="update",
                      records=["paired-1"],quote="B 的条件不明确",scope="需要呈现步骤的练习卡",reason="B 缺少练习的适用条件",
                      before="",after="先核对题目是否给出可检验的适用条件。")
        return dict(summary="两次反馈均指向条件不明确。",changes=expected,knowledgeChanges=[proposed])
    post=dict(runIds=["paired-1","paired-2"])
    with patch.object(attr.runner,"model",side_effect=model) as mocked:
        job=api("POST",["jobs"],post)
        duplicate=api("POST",["jobs"],dict(runIds=list(reversed(post["runIds"]))))
        assert duplicate["id"]==job["id"] and job["status"]=="done" and len(job["versions"])==2,job
        mocked.assert_called_once()
        assert job["knowledgeApplied"] and job["knowledgeCount"]==1
        revised,=job["knowledgeRevisions"]
        assert revised["parent"]==knowledge_card["revision"] and revised["revision"]==attr.sha(path.read_bytes())
        assert "+先核对题目" in revised["diff"]
        assert "先核对题目" in path.read_text() and "先核对题目" not in knowledge_card["body"]
        directory=attr.job_dir(runs,job["id"])
        # A crash between publishing the first version and recording the second one is replayable.
        attr.set_state(directory,status="publishing",versions=job["versions"][:1])
        attr.recover(app,data)
        assert attr.detail(directory)["versions"]==job["versions"]
        mocked.assert_called_once()
    # A concurrent editorial change must survive an attribution run. Rebase against the new card.
    single=dict(runIds=["paired-1"])
    candidate=dict(id=knowledge_card["id"],title=knowledge_card["title"],stage=knowledge_card["stage"],
                   tags=[],action="update",records=["paired-1"],quote="B 的条件不明确",scope="适用条件说明",
                   reason="记录适用条件",before="",after="核对条件所指的读者与场景。")
    def concurrent_edit(*args,**kwargs):
        path.write_text(path.read_text()+"\n运营刚发布的内容。\n")
        return dict(summary="仅调整知识。",changes=[],knowledgeChanges=[candidate])
    with patch.object(attr.runner,"model",side_effect=concurrent_edit):
        conflict=api("POST",["jobs"],single)
    assert conflict["status"]=="conflict" and not conflict.get("knowledgeApplied")
    with patch.object(attr.runner,"model",return_value=dict(summary="保留人工编辑。",changes=[],knowledgeChanges=[candidate])):
        rebased=api("POST",["jobs",conflict["id"],"retry"])
    assert rebased["status"]=="done" and rebased["id"]!=conflict["id"] and not rebased["versions"]
    assert "运营刚发布的内容。" in path.read_text() and candidate["after"] in path.read_text()
    created=dict(candidate,id="check-math-condition",action="create",title="验证练习条件",records=["paired-2"])
    with patch.object(attr.runner,"model",return_value=dict(summary="补充一条方法。",changes=[],knowledgeChanges=[created])):
        new=api("POST",["jobs"],dict(runIds=["paired-2"]))
    assert new["status"]=="done" and new["knowledgeRevisions"][0]["parent"] is None
    assert "[[check-math-condition]]" in (vault/"wiki/xhs/xhs-playbook.md").read_text()
    catalog=read(runs/".versions/imports.json")["skills"]
    for child,parent in zip(job["versions"],parents):
        assert child["parent"]==parent
        assert next(row for row in catalog if row["id"]==child["id"])["parent"]==parent
    assert not (data/"evaluation/active.json").exists()
    try:
        evidence=read(directory/"evidence.json")
        attr.validate_plan(runs,evidence,dict(summary="unrelated",changes=[dict(expected[0],parent="wrong-parent")]))
        raise AssertionError("unrelated version accepted")
    except Problem:pass
    print("归因隔离验收通过：多条盲评证据与 A/B 映射、分项票和理由、仅可选已审记录、原图附件、Skill 与知识双 diff、知识创建/修订、出处回链、并发改卡冲突后重算、请求重放与断点恢复。模型分析使用测试适配器。")


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as tmp:
        os.environ["TUXU_DATA_DIR"]=tmp
        check(Path(tmp))
