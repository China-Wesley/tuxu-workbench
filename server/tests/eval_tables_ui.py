"""Exercise the compiled evaluation module with deterministic, browser-local API fixtures."""
import json
import os
from pathlib import Path
from playwright.sync_api import sync_playwright

ROOT=Path(__file__).resolve().parents[2]
MODULE=Path(os.getenv("TUXU_EVALUATION_MODULE",ROOT/"evaluation/darwin-console/frontend/dist/evaluation-module.js"))
HTML="""<div id="app"></div><script type="module">
import {mountEvaluation} from '/module.js';
window.app=mountEvaluation(document.querySelector('#app'),{initialRoute:'cases',hostSystemTabs:true,
    onNavigate:(path)=>history.replaceState(null,'','#'+path)});
</script>"""
TIME="2026-11-29T06:00:00Z"
CASES=[
    dict(id="pc-1",type="content",title="数学客户笔记",category=["教育","高中数学"],source="客户一",brief="练习安排",created=TIME),
    dict(id="pc-2",type="template",title="英语模板",category=["教育","英语"],source="阅读原文",page=0,pages=[0,1],created=TIME),
]


def check():
    calls=[]
    with sync_playwright() as pw:
        browser=pw.chromium.launch(channel="chrome",headless=True)
        page=browser.new_page()
        page.set_default_timeout(8000)
        def intercept(route):
            path=route.request.url.split("localhost:39991")[-1]
            if path=="/":return route.fulfill(content_type="text/html",body=HTML)
            if path=="/module.js":return route.fulfill(content_type="text/javascript",path=MODULE)
            if path=="/api/production/inputs":
                calls.append("options")
                current="v"+str(len([x for x in calls if x=="options"]))
                family=lambda key,title=None:dict(name=key,title=title or key,latest=current,versions=[dict(id=current,label=current,number=2),dict(id="old",label="旧版",number=1)])
                data=dict(skillFamilies=[family("编排"),family("选模"),family("tuxu-render-note","单卡图文生成")],templateSkillFamily=family("制版"),
                    modelDefaults={"content":{"provider":"codex","model":"new-model"},"template":{"provider":"bailian","model":"qwen-plus"}})
            elif path=="/api/production/cases/pc-1/templates":
                data={"defaultTemplateId":None,"templates":[dict(id="fixed",name="数学卡片",revision=3)]}
            elif path=="/api/state":data={"cases":[dict(id="old-case",title="历史笔记",pages=1,comments=0,preview="")],
                "runs":[dict(id="old-run",case_id="old-case",title="历史实验",stage="judge_interrupted",created=TIME)]}
            elif path=="/api/runs/old-run":data=dict(id="old-run",case_id="old-case",title="历史实验",stage="judge_interrupted",
                reference=dict(images=[],comments=[]),round=1,bundle={"sides":{s:{"images":["/test.png"]} for s in ("A","B")}})
            elif path=="/api/versions":data={"skills":[],"judges":[]}
            elif path=="/api/production/state":data={"cases":CASES,"runs":[dict(id="pr-old",case_id="pc-1",type="content",mode="paired",stage="review",created=TIME,title="旧记录")]}
            elif path=="/api/production/runs":
                calls.append(route.request.post_data_json)
                data={"id":"pr-submitted"}
            elif path=="/api/production/runs/pr-submitted":
                data=dict(id="pr-submitted",case_id="pc-1",type="content",mode="paired",stage="reviewed",
                          choice="A",fieldChoices={},arms=[],title="已提交",created=TIME)
            elif path in ("/api/production/runs/pr-old","/api/production/runs/pr-old/review"):
                data=dict(id="pr-old",case_id="pc-1",type="content",mode="paired",stage="review",
                          arms=[dict(label=label,stage="review") for label in ("A","B")],title="旧记录",created=TIME)
                if path.endswith("/review"):
                    data.update(stage="reviewed",**route.request.post_data_json)
                    for arm,role,version in zip(data["arms"],("experiment","control"),("old",None)):
                        arm.update(role=role,modelConfig=dict(provider="bailian",model="qwen-plus"),
                                   skills=[dict(name="tuxu-render-note",version=version)])
            else:data={}
            route.fulfill(content_type="application/json",body=json.dumps(data))
        page.route("http://localhost:39991/**",intercept)
        page.goto("http://localhost:39991/")
        rows=page.locator(".pe-list-table tbody tr")
        rows.nth(1).wait_for()
        assert rows.count()==2
        page.get_by_role("combobox",name="用例类型").select_option("content")
        assert rows.count()==1 and "内容生产评测" in rows.inner_text()
        page.get_by_role("button",name="执行评测").click()
        assert page.get_by_role("button",name="开始 A/B 评测").is_disabled()
        page.get_by_label("模板选择方式").select_option("auto")
        experiment=page.get_by_role("combobox",name="实验组 · 选模")
        assert experiment.input_value()=="v1"
        experiment.select_option("old")
        page.get_by_role("button",name="取消",exact=True).click()
        page.get_by_role("button",name="执行评测").click()
        page.get_by_label("模板选择方式").select_option("auto")
        assert experiment.input_value()=="v2"
        page.get_by_role("combobox",name="对照组 · 模型服务").select_option("bailian")
        page.get_by_role("textbox",name="对照组 · 模型标识").fill("local-custom")
        with page.expect_response(lambda r:r.url.endswith("/api/production/runs") and r.request.method=="POST"):
            page.get_by_role("button",name="开始 A/B 评测").click()
        posted=next(x for x in calls if isinstance(x,dict))
        assert posted["arms"]["control"]["modelConfig"]==dict(provider="bailian",model="local-custom")
        assert posted["arms"]["experiment"]["modelConfig"]["model"]=="new-model"
        assert set(posted["arms"]["experiment"]["skills"].values())=={"v2"}
        assert posted["templateSelection"]=={"mode":"auto"}
        page.evaluate("app.navigate('cases/content')")
        page.get_by_role("button",name="执行评测").click()
        page.get_by_label("两组共用模板").select_option("fixed")
        assert experiment.count()==0
        assert page.get_by_label("对照组 · 单卡图文生成").input_value()=="old"
        assert page.get_by_label("实验组 · 单卡图文生成").input_value()=="v3"
        page.get_by_label("对照组 · 单卡图文生成").select_option("v3")
        page.get_by_label("实验组 · 单卡图文生成").select_option("old")
        with page.expect_response(lambda r:r.url.endswith("/api/production/runs") and r.request.method=="POST"):
            page.get_by_role("button",name="开始 A/B 评测").click()
        fixed=[x for x in calls if isinstance(x,dict)][-1]
        assert fixed["templateSelection"]=={"mode":"manual","templateId":"fixed","revision":3}
        assert fixed["arms"]["control"]["skills"]=={"tuxu-render-note":"v3"}
        assert fixed["arms"]["experiment"]["skills"]=={"tuxu-render-note":"old"}
        assert fixed["arms"]["control"]["modelConfig"]==fixed["arms"]["experiment"]["modelConfig"]
        page.evaluate("app.navigate('cases/template')")
        page.get_by_role("button",name="执行评测").click()
        assert page.get_by_label("拆层引擎").input_value()=="codex"
        assert page.get_by_label("替换规则 · 模型服务").input_value()=="codex"
        assert page.get_by_label("替换规则 · 模型标识").input_value()=="default"
        assert page.get_by_role("combobox",name="制版",exact=True).input_value()=="v4"
        page.get_by_role("button",name="取消",exact=True).click()
        page.evaluate("app.navigate('runs')")
        assert "A/B · 每组 1 份" in page.locator(".pe-records-table").inner_text()
        for old in ["cases/legacy","cases/old-case"]:
            page.evaluate("(route)=>app.navigate(route)",old)
            page.get_by_role("combobox",name="用例类型").wait_for()
            assert page.url.endswith("#cases") and rows.count()==2
            assert page.get_by_text("历史对照用例",exact=True).count()==0
            assert page.get_by_role("link",name="历史笔记").count()==0
        page.evaluate("app.navigate('runs/by-case/old-case')")
        page.locator(".pe-records-table tbody tr").first.wait_for()
        assert page.locator(".pe-records-table tbody tr").count()==1
        page.get_by_role("link",name="历史实验").click()
        page.get_by_role("heading",name="评审单").wait_for()
        assert page.get_by_role("button",name="提交评审").count()==0
        assert page.get_by_role("button",name="在原作品上重试阅卷").count()==0
        assert page.get_by_role("radio").first.is_disabled()
        page.get_by_role("button",name="返回执行记录").click()
        page.get_by_role("link",name="返回用例列表").click()
        page.get_by_role("combobox",name="用例类型").wait_for()
        assert rows.count()==2
        page.evaluate("app.navigate('runs/pr-old')")
        fields=page.get_by_role("group",name="分别评价封面、标题、正文和标签")
        fields.wait_for()
        for name in ("封面","标题","正文","标签"):
            assert fields.get_by_label(name,exact=True).is_visible()
        assert page.get_by_role("heading",name="分组揭晓").count()==0
        fields.get_by_label("标题",exact=True).select_option("B")
        page.get_by_role("radio",name="选 A",exact=True).check()
        page.get_by_role("button",name="提交评审并揭晓分组").click()
        table=page.get_by_role("table",name="A、B 两组实际执行配置")
        table.get_by_role("link",name="单卡图文生成 V1 版本详情").wait_for()
        assert table.get_by_role("columnheader").all_text_contents()==["执行配置","A 稿 · 实验组","B 稿 · 对照组"]
        assert table.get_by_role("row",name="生成模型").get_by_role("cell").all_text_contents()==["百炼 · qwen-plus"]*2
        assert table.get_by_role("row",name="单卡图文生成").get_by_role("cell").all_text_contents()==["V1","项目内置版本"]
        assert table.get_by_role("link").get_attribute("href").endswith("skills/tuxu-render-note/old")
        assert page.locator(".pe-field-results dd").all_text_contents()==["未评价","选 B","未评价","未评价"]
        standalone=browser.new_page()
        standalone.route("http://localhost:39991/module.js",lambda r:r.fulfill(content_type="text/javascript",path=MODULE))
        standalone.route("http://localhost:39991/",lambda r:r.fulfill(content_type="text/html",
            body=HTML.replace("initialRoute:'cases',hostSystemTabs:true","initialRoute:'cases/legacy',standalone:true")))
        standalone.route("http://127.0.0.1:8743/",lambda r:r.fulfill(content_type="text/html",body="<main></main>"))
        standalone.goto("http://localhost:39991/")
        standalone.wait_for_url("http://127.0.0.1:8743/#evaluate/cases")
        browser.close()
    print("通过：新版用例列表、类型筛选、A/B 提交、模板设置、旧用例链接归并、历史评审与返回导航。")


if __name__=="__main__":
    check()
