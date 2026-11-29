"""Verify that production choices contain only available categories and templates."""
import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import providers
from store import Problem


def check():
    customer = dict(name="高中数学课程", category="教育", sub="数学")
    paths = [["教育","数学"], ["教育","英语"]]
    templates = [dict(name=name,renderSpec=dict(note={"title":name},layers=[]),replacementRules={})
                 for name in ("招生便签","错题笔记")]
    instructions = "旧规则：无匹配时返回 UNSUITABLE。"

    with patch.object(providers,"remote",side_effect=AssertionError("唯一候选不需要模型")):
        category = providers.select_category(paths[:1],customer,"条件变化",instructions)
        template, receipt = providers.select(templates[:1],customer,"例题","条件变化",[],instructions)
        assert category["path"]==paths[0] and template is templates[0]
        for selection in [category,receipt]:
            assert len(selection["options"])==1 and "requestId" not in selection
            assert selection["provider"]=="唯一候选，直接选用"
        try:
            providers.select_category([],customer,"条件变化",instructions)
        except Problem as error:
            assert error.status==422
        else:
            raise AssertionError("空候选不能生成选择回执")

    def answer(_,key,payload):
        step,q = next(iter(payload["questions"].items()))
        keys = list(q["criteria"])
        assert keys==(["C001","C002"] if step=="category" else ["T001","T002"])
        assert "必须从 criteria" in q["instructions"]
        return dict(id="receipt",model="test",answers={step:dict(choice=keys[1],confidence=.4,
                    probabilities={keys[0]:.49,keys[1]:.51})})

    with patch.object(providers,"remote",side_effect=answer):
        assert providers.select_category(paths,customer,"条件变化",instructions)["path"]==paths[1]
        template, receipt = providers.select(templates,customer,"例题","条件变化",[],instructions)
        assert template is templates[1] and receipt["input"]["questions"]["template"]["criteria"]==receipt["options"]

    with patch.object(providers,"remote",return_value=dict(id="bad",model="test",answers=dict(
            template=dict(choice="UNSUITABLE",confidence=.6,probabilities={"T001":.5,"T002":.5})))):
        try:
            providers.select(templates,customer,"例题","条件变化",[],instructions)
        except Problem as error:
            assert error.status==502
        else:
            raise AssertionError("服务端返回候选集合以外的键，应判为无效回执")
    print("通过：空候选、唯一候选、多类目与多模板强制选一、旧版 Skill 和无效回执。")


if __name__=="__main__":
    check()
