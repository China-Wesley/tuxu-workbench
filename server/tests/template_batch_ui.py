"""Browser regression for selecting, splitting, editing and saving an ordered template."""
import asyncio
from collections import Counter
from copy import deepcopy
from pathlib import Path
from urllib.parse import urlsplit

from playwright.async_api import async_playwright, expect

WEB = Path(__file__).resolve().parents[2] / "web"
ORIGIN = "http://localhost:39992"
ORDER = [2, 0, 3]
NOTE = {"title": "四页笔记", "body": "图文模板浏览器回归", "tags": ["数学"]}
MATERIAL = dict(NOTE, id="sample", category="教育", sub="数学",
                images=[f"/media/{page}-original.svg" for page in range(4)])


def spec(page):
    def layer(key, kind, x, width):
        return dict(id=key, kind=kind, text=f"原图 {page + 1} 文字" if kind == "text" else "",
                    x=x, y=0, width=width, height=60, image=f"/media/{page}-{key}.svg",
                    maxChars=25, maxLines=2, required=False, replaceable=kind == "text",
                    customerField="")
    return dict(size=[100, 60], source=MATERIAL["images"][page], note=NOTE,
                provider={"engine": "codex", "accepted": 1},
                layers=[layer("BG", "background", 0, 100), layer("L01", "text", 8, 30)])


class Workspace:
    def __init__(self, render_spec=spec):
        self.render_spec = render_spec
        self.started = {i: asyncio.Event() for i in range(4)}
        self.replies = {i: asyncio.Queue() for i in range(4)}
        self.requests = []
        self.completed = []
        self.saves = []
        self.templates = []
        self.unexpected = []

    async def serve(self, route):
        req = route.request
        parsed = urlsplit(req.url)
        path = parsed.path
        if f"{parsed.scheme}://{parsed.netloc}" != ORIGIN:
            self.unexpected.append(req.url)
            return await route.abort()
        if path in {"/", "/app.js", "/style.css"}:
            return await route.fulfill(path=WEB / (path.lstrip("/") or "index.html"))
        if path == "/api/workspace/state":
            return await route.fulfill(json={"materials": [MATERIAL], "templates": self.templates,
                                            "customers": [], "jobs": [], "sessions": [], "records": []})
        if path == "/api/engines":
            return await route.fulfill(json={})
        if path.startswith("/media/"):
            return await route.fulfill(content_type="image/svg+xml", body=(
                '<svg xmlns="http://www.w3.org/2000/svg" width="100" height="60">'
                '<rect width="100" height="60" fill="#f5dfca"/></svg>'))
        if path == "/api/template/analyze" and req.method == "POST":
            payload = req.post_data_json
            page = payload["page"]
            self.requests.append(payload)
            self.started[page].set()
            success = await self.replies[page].get()
            self.completed.append(page)
            if not success:
                return await route.fulfill(status=503, json={"error": "此页模拟识别中断"})
            return await route.fulfill(json={"analysisId": f"a-{page}", "renderSpec": self.render_spec(page)})
        if path == "/api/template/save" and req.method == "POST":
            self.saves.append(req.post_data_json)
            item = deepcopy(req.post_data_json["item"])
            for p in item["pages"]:
                original = self.render_spec(p["sourcePage"])
                for layer in original["layers"]:
                    layer.update(p["layers"][layer["id"]])
                p["renderSpec"] = original
            item.update(id="saved", materialId=MATERIAL["id"], detailRevision=1,
                        renderSpec=item["pages"][0]["renderSpec"])
            self.templates[:] = [item]
            return await route.fulfill(json=item)
        self.unexpected.append(f"{req.method} {path}")
        await route.abort()


async def check(browser, failed_page=None):
    context = await browser.new_context(viewport={"width": 1450, "height": 940})
    workspace = Workspace()
    await context.route("**/*", workspace.serve)
    page = await context.new_page()
    page.set_default_timeout(5500)
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    action = lambda name: page.locator(f'[data-action="{name}"]')
    thumb = lambda i: page.get_by_role("button", name=f"编辑原图 {i+1}", exact=True)
    try:
        await page.goto(ORIGIN + "/#intake/sample")
        checks = page.locator("[data-template-page]")
        await expect(checks).to_have_count(4)
        for box in await checks.all():
            await expect(box).to_be_checked()
        await page.get_by_role("checkbox", name="纳入原图 2").uncheck()
        await thumb(2).click()
        await page.get_by_role("button", name="当前页前移").click()
        await expect(action("sourceThumb").first).to_have_attribute("data-id", "2")

        # One click must issue all three requests before even the first response.
        await action("analyze").click()
        try:
            await asyncio.wait_for(asyncio.gather(*(workspace.started[p].wait() for p in ORDER)), 6)
        except asyncio.TimeoutError:
            raise AssertionError(f"一次拆层应启动所选页 {ORDER}，实际请求 {[r['page'] for r in workspace.requests]}") from None
        assert sorted(r["page"] for r in workspace.requests) == sorted(ORDER)
        assert all(r["engine"] == "codex" and r["materialId"] == "sample" for r in workspace.requests)
        await expect(page.locator("#recognitionProgress")).to_be_visible()
        await expect(action("saveTemplate")).to_have_count(0)

        # Release replies in the opposite order to the selected page sequence.
        for i in reversed(ORDER):
            async with page.expect_response(lambda r, i=i: r.url.endswith("/api/template/analyze")
                                            and r.request.post_data_json["page"] == i):
                workspace.replies[i].put_nowait(i != failed_page)
            if i == ORDER[-1]:
                await expect(page.locator("#recognitionProgress")).to_contain_text("已完成 1 / 3 页")
                await expect(page.locator(f'[data-source-page="{i}"] [data-page-state]')).to_have_attribute("data-page-state", "done")
        assert workspace.completed == list(reversed(ORDER))
        if failed_page is not None:
            retry = page.get_by_role("button", name="重试未完成的 1 页")
            await expect(retry).to_be_visible()
            await expect(page.locator("#recognitionProgress")).to_contain_text("此页模拟识别中断")
            await expect(page.locator("#recognitionProgress")).to_contain_text("已完成 2 / 3 页")
            await expect(action("saveTemplate")).to_have_count(0)
            async with page.expect_request(lambda r: r.url.endswith("/api/template/analyze")) as sent:
                await retry.click()
            assert (await sent.value).post_data_json["page"] == failed_page
            workspace.replies[failed_page].put_nowait(True)

        await expect(page.locator(".plate-workspace")).to_be_visible()
        requests_after_split = len(workspace.requests)
        for i in ORDER:
            await thumb(i).click()
            await expect(page.locator('.plate-layer [data-action="layer"][data-id="L01"]')).to_contain_text(f"原图 {i+1} 文字")
            await action("replay").click()
            replay = page.frame_locator('iframe[title="分层 HTML 预览"]')
            await expect(replay.locator("main img")).to_have_count(2)
            await expect(replay.locator('main [data-layer="L01"]')).to_have_attribute("src", ORIGIN + f"/media/{i}-L01.svg")
            await page.get_by_role("button", name="HTML 源码").click()
            await expect(page.locator(".html-code")).to_contain_text(f"/media/{i}-L01.svg")
            await page.get_by_role("button", name="关闭", exact=True).click()
            await page.get_by_role("spinbutton", name="图层X").fill(str(14 + i))
            await page.get_by_role("spinbutton", name="图层X").press("Tab")
            await page.get_by_label("图片替换要求", exact=True).fill(f"原图 {i+1} 保留 @L01")
        assert not workspace.saves
        # Cached receipts and in-editor changes survive returning to the selection step.
        await action("backEditor").click()
        await action("analyze").click()
        await expect(page.locator(".plate-workspace")).to_be_visible()
        for i in ORDER:
            await thumb(i).click()
            await expect(page.get_by_role("spinbutton", name="图层X")).to_have_value(str(14 + i))
            await expect(page.get_by_label("图片替换要求", exact=True)).to_have_value(f"原图 {i+1} 保留 @L01")
        await page.get_by_label("笔记替换要求", exact=True).fill("笔记提及 @P2.L01")
        await action("saveTemplate").click()
        await page.wait_for_url("**/#template/saved")

        assert len(workspace.requests) == requests_after_split
        expected = Counter(ORDER)
        if failed_page is not None:
            expected[failed_page] += 1
        assert Counter(r["page"] for r in workspace.requests) == expected
        assert len(workspace.saves) == 1
        payload = workspace.saves[0]
        assert payload["kind"] == "templates" and payload["item"]["replacementRules"]["note"] == "笔记提及 @P2.L01"
        pages = payload["item"]["pages"]
        assert [p["sourcePage"] for p in pages] == ORDER
        for p in pages:
            i = p["sourcePage"]
            assert p["analysisId"] == f"a-{i}" and p["layers"]["L01"]["x"] == 14 + i
            assert p["replacementRules"]["cover"] == f"原图 {i+1} 保留 @L01"
        assert not workspace.unexpected, workspace.unexpected
        assert not errors, errors
    finally:
        await context.close()


async def check_larger_batch(browser):
    """The fourth selected page starts when a worker frees up, including during navigation."""
    context = await browser.new_context(viewport={"width": 1450, "height": 940})
    workspace = Workspace()
    await context.route("**/*", workspace.serve)
    page = await context.new_page()
    page.set_default_timeout(5500)
    try:
        await page.goto(ORIGIN + "/#intake/sample")
        await page.locator('[data-action="analyze"]').click()
        await asyncio.wait_for(asyncio.gather(*(workspace.started[p].wait() for p in range(3))), 6)
        await expect(page.locator('#recognitionProgress')).to_contain_text("1 页排队中")
        assert not workspace.started[3].is_set()
        await page.get_by_role("link", name="客户档案", exact=True).click()
        await page.wait_for_url("**/#customers")
        workspace.replies[1].put_nowait(True)
        await asyncio.wait_for(workspace.started[3].wait(), 6)
        for i in (3, 0, 2):
            workspace.replies[i].put_nowait(True)
        await page.go_back()
        await expect(page.locator(".plate-workspace")).to_be_visible()
        await expect(page.locator('[data-page-state="done"]')).to_have_count(4)
        assert Counter(r["page"] for r in workspace.requests) == Counter(range(4))
        assert not workspace.saves and not workspace.unexpected
    finally:
        await context.close()


async def main():
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(channel="chrome", headless=True)
        await check(browser)
        await check(browser, failed_page=0)
        await check_larger_batch(browser)
        await browser.close()
    print("通过：一次拆全所选页、乱序回执不改页序；保存前逐页编辑图层和 HTML 预览，单页失败仅续拆失败页，排除未选图并一次保存整份模板。")


if __name__ == "__main__":
    asyncio.run(main())
