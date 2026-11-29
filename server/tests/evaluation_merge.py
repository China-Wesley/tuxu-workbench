"""Exercise the integrated HTTP service using a new workspace and synthetic model response."""

import json
import os
from pathlib import Path
import sys
import tempfile
import threading
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from unittest.mock import patch

SERVER = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SERVER))


def check():
    import serve
    import stage_settings
    from store import DATA, init

    init()
    with serve.ThreadingHTTPServer(("127.0.0.1", 0), serve.Handler) as http:
        thread = threading.Thread(target=http.serve_forever, daemon=True)
        thread.start()
        root = "http://127.0.0.1:" + str(http.server_port)

        def request(path, data=None):
            req = Request(
                root + path,
                data=None if data is None else json.dumps(data).encode(),
                headers={"Content-Type": "application/json", "Origin": root},
            )
            with urlopen(req, timeout=40) as response:
                if "json" in response.getheader("Content-Type"):
                    return json.load(response)
                return response.read()

        api = "/api/evaluation/"
        try:
            assert b"mountEvaluation" in request("/evaluation-module.js")
            assert request(api + "workbench")["workspace"] == str(DATA)
            assert request("/api/workspace/state")["jobs"] == []
            assert request(api + "studio/source") == {"draws": []}
            assert request(api + "studio/batches") == {"batches": [], "connected": True}
            assert request(api + "state")["cases"]
            import base64, io
            from PIL import Image

            buf = io.BytesIO()
            Image.new("RGB", (320, 320), "green").save(buf, "PNG")
            note = request(
                "/api/workspace/materials",
                dict(
                    title="合成素材",
                    body="内容",
                    category="测试",
                    sub="测试",
                    images=[
                        "data:image/png;base64,"
                        + base64.b64encode(buf.getvalue()).decode()
                    ],
                ),
            )
            case = request(api + "studio/material-case", {"material_id": note["id"]})
            assert case == request(
                api + "studio/material-case", {"material_id": note["id"]}
            )
            ref = request(api + "cases/" + case["case_id"])
            assert ref["data"]["workbenchMaterial"]["id"] == note["id"]
            assert request(
                api + "cases/" + case["case_id"] + "/references/1"
            ).startswith(b"\x89PNG")
            assert any(
                n["kind"] == "card"
                for n in request(api + "knowledge/structure")["nodes"]
            )
            import production
            selector_url=api+"selection-skill"
            initial=request(selector_url)
            assert initial["active"] is None and production.selection_skill()[1]["version"]==initial["builtin"]
            original_selector=request(api+"versions/skills/"+initial["builtin"])
            revised=request(api+"versions/skills",dict(parent=initial["builtin"],note="选模指令验收",
                            content=original_selector["content"]+"\n比较候选时核对可替换区域。\n"))
            request(selector_url+"/activate",dict(id=revised["id"],expected=None))
            prompt,revision=production.selection_skill()
            assert revision["version"]==revised["id"] and "比较候选时核对可替换区域" in prompt
            try:
                request(selector_url+"/activate",dict(id=initial["builtin"],expected=None))
                raise AssertionError("stale selector activation allowed")
            except HTTPError as err:
                assert err.code==409
            request(selector_url+"/activate",dict(id=None,expected=revised["id"]))
            for stage in ("template", "content"):
                path = api + "system-config/" + stage
                cfg = request(path)
                assert (
                    cfg["production"]["connected"]
                    and cfg["production"]["active"] is None
                )
                assert cfg["versions"] == [], "启动工作台不应自动登记生产配置"
                family = "tuxu-produce-template" if stage=="template" else "tuxu-render-note"
                versions=request(api+"versions")["skills"]
                skill=next(v["id"] for v in versions if v.get("name")==family)
                base=request(path,dict(provider="bailian",model="qwen-plus",skill_id=skill,note="模拟旧配置"))
                cfg=request(path)
                assert base["id"] in cfg["production"]["eligible"]
                values = dict(
                    base["config"],
                    parent=base["id"],
                    model="synthetic-test-model",
                    note="合并验收",
                )
                if stage == "template":
                    original = request(api + "versions/skills/" + values["skill_id"])
                    assert original["name"] == "tuxu-produce-template"
                    modified = original["content"].replace("## 从 Codex 单独调用", "验收派生指令。\n\n## 从 Codex 单独调用")
                    values["skill_id"] = request(api + "versions/skills", {
                        "parent": original["id"], "note": "独立验收", "content": modified,
                    })["id"]
                record = request(path, values)
                assert (
                    request(path + "/activate", dict(id=record["id"], expected=None))[
                        "active"
                    ]
                    == record["id"]
                )
                resolved = stage_settings.binding(DATA, stage)
                assert (
                    resolved["id"] == record["id"]
                    and resolved["model"] == "synthetic-test-model"
                )
                try:
                    request(path + "/activate", dict(id=base["id"], expected=None))
                    raise AssertionError("stale activation allowed")
                except HTTPError as err:
                    assert err.code == 409
                if stage == "template":
                    with patch.object(
                        serve,
                        "qwen",
                        return_value=({"cover": "cover", "note": "note"}, "test"),
                    ) as qwen:
                        receipt = request(
                            "/api/template-rules", dict(layers=[], note={})
                        )
                        assert (
                            receipt["configVersion"] == record["id"]
                            and "验收派生指令。" in qwen.call_args.args[0]
                            and receipt["ruleSkill"]["version"] == values["skill_id"]
                            and receipt["ruleSkill"]["sha256"] == resolved["skill_sha256"]
                        )
                        assert qwen.call_args.kwargs["model"] == values["model"]
                else:
                    assert (
                        resolved["instructions"]
                        and resolved["skill_id"] == base["config"]["skill_id"]
                    )
                request(path + "/activate", dict(id=None, expected=record["id"]))
            with patch.object(serve, "qwen", return_value=({"cover":"封面规则","note":"笔记规则"},"local-test")) as qwen:
                builtin = request("/api/template-rules", {"layers":[],"note":{}})
                assert builtin["ruleSkill"]["name"] == "tuxu-produce-template" and builtin["configVersion"] is None
                assert "替换要求" in qwen.call_args.args[0] and "验收派生指令。" not in qwen.call_args.args[0]
            analysis = request("/api/template/analyze", {"materialId":note["id"], "engine":"local",
                                                       "boxes":[{"kind":"text","text":"原题","box":[10,10,60,40]}]})
            item = {"name":"合成验收模板","category":"测试","sub":"测试","analysisId":analysis["analysisId"],
                    "replacementRules":{"cover":builtin["cover"],"note":builtin["note"]},
                    "layers":{l["id"]:l for l in analysis["renderSpec"]["layers"]},
                    "ruleSource":"AI 草稿","ruleConfigVersion":builtin["configVersion"],"ruleSkill":builtin["ruleSkill"]}
            saved = request("/api/template/save", {"kind":"templates","item":item})
            assert request("/api/workspace/state")["templates"][0]["ruleSkill"] == builtin["ruleSkill"]
            assert saved["renderSpec"]["note"]["title"] == note["title"]
            # The shipped orchestrator and a pinned evaluation branch can run side by side.
            import workflow
            from store import db, get
            name=production.ORCHESTRATOR
            base_id=request(api+"orchestration-skill")["builtin"]
            original=request(api+"versions/skills/"+base_id)
            instructions,reference=production.skill(name)
            assert reference["version"]==base_id and "tuxu-select-template" in instructions
            alternative=original["content"].replace("## 从 Codex 单独调用","独立评测要求。\n\n## 从 Codex 单独调用",1)
            branch=request(api+"versions/skills",dict(parent=base_id,content=alternative,note="独立评测分支"))
            archived=stage_settings.archived_skill(DATA,branch["id"],name)
            pinned=(archived["instructions"],dict(name=name,version=branch["id"],sha256=archived["skill_sha256"]))
            assert "独立评测要求" in pinned[0] and request(api+"orchestration-skill")["builtin"]==base_id
            customer=dict(id="synthetic",name="测试",category="测试",sub="测试",facts={})
            case=dict(customer=customer,template=saved)
            payload=dict(customerId="synthetic",brief="测试编排",count=1)
            with patch.object(workflow,"start_production_thread",side_effect=["studio","evaluation"]):
                current=workflow.submit(dict(payload,requestId="studio"),True,case)
                custom=workflow.submit(dict(payload,requestId="evaluation"),True,case,orchestration_snapshot=pinned)
            with db() as c:
                job=workflow.job(c,current["jobIds"][0])
                active_draw=get(c,"draws",current["drawId"])
                custom_draw=get(c,"draws",custom["drawId"])
            assert (active_draw["orchestrationInstructions"],active_draw["skills"][0])==(instructions,reference)
            assert (custom_draw["orchestrationInstructions"],custom_draw["skills"][0])==pinned
            direction=dict(action="prepare_card",card="A",focus="测试")
            with patch.object(workflow,"select_category",return_value={"path":["测试","测试"]}) as select_category, \
                 patch.object(workflow,"cli",return_value=("studio",json.dumps(direction),None)) as cli, \
                 patch.object(workflow,"service_key",return_value=True), \
                 patch.object(workflow,"select",return_value=(saved,{"choice":"T001"})) as select, \
                 patch.object(workflow,"generate_card") as render:
                workflow.produce(job)
                assert cli.call_args.args[2].startswith(instructions)
                assert select_category.call_args.args[-1]==select.call_args.args[-1]==active_draw["selectionInstructions"]
                assert job["selection"]["skill"]==job["categorySelection"]["skill"]==active_draw["selectionSkill"]
                render.assert_called_once()
            # Archived inline configurations keep their original instructions and provenance.
            path=api+"system-config/template"
            older=request(path,dict(parent=request(path)["versions"][-1]["id"],provider="bailian",
                                    model="qwen-plus",instructions="历史配置自带拆层规则",note="模拟旧内联配置"))
            assert stage_settings.binding(DATA,"template",older["id"])["instructions"] == older["config"]["instructions"]
            try:
                request(api + "../private/source.json")
                raise AssertionError("private path visible")
            except HTTPError as err:
                assert err.code in (400, 404)
            print(
                "通过：工作台同源模块与接口、独立资料目录、知识卡、批次源、原生 Skill、模板与内容配置启用和回退、实际模板调用参数、并发保护。"
            )
        finally:
            http.shutdown()
            thread.join()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as directory:
        os.environ["TUXU_DATA_DIR"] = directory
        check()
