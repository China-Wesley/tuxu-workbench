"""Regression for headless submission and continuing a declined template selection."""
import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def run():
    import serve
    import workflow
    from store import Problem, db, dump, get, init, put

    init()
    customer = dict(id="customer", name="数学练习", category="教育", sub="高中", facts={})
    template = dict(id="template", name="数学笔记", category="教育", sub="高中",
                    renderSpec={"source":"cover","note":{"title":"练习","body":"例题"}})
    with db(True) as c:
        put(c,"customers",customer)
        put(c,"templates",template)
    direction = {"action":"prepare_card","card":"A","focus":"数学条件改变"}
    payload = {"requestId":"new-request","count":1,"brief":"做一份数学练习","customerId":"customer"}
    with patch.object(workflow,"start_production_thread",return_value="session") as start, \
         patch.object(workflow,"cli",side_effect=AssertionError("submission must not wait on inference")):
        result=workflow.submit(payload,True)
        assert workflow.submit(payload,True)==result
        start.assert_called_once_with(payload["brief"])
        key=result["jobIds"][0]
    with db() as c:
        j=workflow.job(c,key)
        batch=get(c,"draws",result["drawId"])
    assert j["status"]=="queued" and "directive" not in j
    assert [s["name"] for s in batch["skills"]]==["tuxu-produce-content","tuxu-select-template","tuxu-render-note"]
    category={"path":["教育","高中"]}
    refusal={"provider":"测试","choice":"UNSUITABLE","requestId":"original"}
    with patch.object(workflow,"cli",return_value=("session",dump(direction),None)) as cli, \
         patch.object(workflow,"select_category",return_value=category) as choose_category, \
         patch.object(workflow,"service_key",return_value=True), \
         patch.object(workflow,"select",return_value=(None,refusal)) as choose_template:
        workflow.produce(j)
    cli.assert_called_once()
    knowledge=batch["knowledge"]
    assert knowledge[workflow.ORCHESTRATOR][0]["revision"] in cli.call_args.args[2]
    assert choose_category.call_args.kwargs["knowledge"]==choose_template.call_args.kwargs["knowledge"]==knowledge[workflow.SELECTOR]
    assert knowledge[workflow.SELECTOR] and knowledge[workflow.RENDERER]
    assert cli.call_args.args[:2]==("session","directive:"+key) and "图序内容生产" in cli.call_args.args[2]
    with db() as c:
        j=workflow.job(c,key)
        assert j["status"]=="no_match" and j["selection"]==refusal and "error" not in j
    endpoint="/api/workspace/jobs/"+key+"/retry"
    try:
        serve.route(endpoint,{})
        raise AssertionError("a valid Jev refusal cannot silently reroll")
    except Problem as e:
        assert e.status==409
    summary=serve.state()["draws"][0]
    assert summary["knowledgeRefs"][workflow.SELECTOR][0]["revision"] and "knowledge" not in summary
    assert "candidatePreviews" not in summary and "candidates" not in summary and "renderInstructions" not in summary
    print("通过：无需等待模型即可返回真实会话回执、工作线程首轮执行 Skill、请求去重、拒选作为有效结果、保留原回执、结果不重抽。")


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as directory:
        os.environ["TUXU_DATA_DIR"]=directory
        run()
