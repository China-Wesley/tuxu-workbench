"""Isolated desktop and mobile browser checks for template metadata and per-layer controls."""
import asyncio

from playwright.async_api import async_playwright, expect

from template_batch_ui import MATERIAL, ORIGIN, Workspace, spec


def two_text_layers(page):
    result = spec(page)
    layer = dict(result["layers"][1], id="L02", text=f"原图 {page + 1} 副标题",
                 maxChars=29, x=36, customerField="课程名称", image=f"/media/{page}-L02.svg")
    result["layers"].append(layer)
    return result


async def check_metadata_layout(page, width):
    meta = page.locator(".template-meta")
    await expect(meta).to_be_visible()
    inputs = [meta.locator("#" + key) for key in ("tname", "category", "sub")]
    for control in inputs:
        await expect(control).to_be_visible()
        await expect(control).to_be_editable()
    bounds = [await control.bounding_box() for control in inputs]
    picker = await page.locator(".template-page-picker").bounding_box()
    assert max(r["y"] + r["height"] for r in bounds) <= picker["y"] + 1, (width, bounds, picker)
    if width > 1000:
        assert max(r["y"] for r in bounds) - min(r["y"] for r in bounds) < 8, (width, bounds)
        assert all(left["x"] + left["width"] <= right["x"] + 1 for left, right in zip(bounds, bounds[1:]))
    else:
        assert bounds[0]["y"] + bounds[0]["height"] <= max(r["y"] for r in bounds) + 1, bounds
    assert min(r["x"] for r in bounds) >= 0 and max(r["x"] + r["width"] for r in bounds) <= width + 1
    assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1"), width


async def check(browser, width):
    workspace = Workspace(render_spec=two_text_layers)
    context = await browser.new_context(viewport={"width": width, "height": 900})
    await context.route("**/*", workspace.serve)
    page = await context.new_page()
    page.set_default_timeout(4500)
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    meta = page.locator(".template-meta")
    properties = page.locator("section.layer-properties")
    values = {"tname": "期中复习图文", "category": "K12教育", "sub": "高中 / 高中数学"}
    choice = lambda key: page.locator(f'.plate-layer [data-action="layer"][data-id="{key}"]')
    thumb = lambda n: page.get_by_role("button", name=f"编辑原图 {n}", exact=True)

    async def edit_layer(max_chars, max_lines, binding, required):
        await properties.get_by_label("最多字数", exact=True).fill(str(max_chars))
        await properties.get_by_label("最多行数", exact=True).fill(str(max_lines))
        await properties.get_by_label("绑定客户字段", exact=True).fill(binding)
        await properties.get_by_label("必留槽位", exact=True).set_checked(required)

    async def expect_layer(max_chars, max_lines, binding, required):
        await expect(properties.get_by_label("最多字数", exact=True)).to_have_value(str(max_chars))
        await expect(properties.get_by_label("最多行数", exact=True)).to_have_value(str(max_lines))
        await expect(properties.get_by_label("绑定客户字段", exact=True)).to_have_value(binding)
        assert await properties.get_by_label("必留槽位", exact=True).is_checked() == required

    try:
        await page.goto(ORIGIN + "/#intake/sample")
        await check_metadata_layout(page, width)
        await expect(meta.locator("#tname")).to_have_value(MATERIAL["title"])
        for key, value in values.items():
            await meta.locator("#" + key).fill(value)
        # Toggling the page selection re-renders the intake before any analysis starts.
        for i in (3, 4):
            await page.get_by_role("checkbox", name=f"纳入原图 {i}").uncheck()
        for i in (0, 1):
            workspace.replies[i].put_nowait(True)
        await page.locator('[data-action="analyze"]').click()
        await expect(page.locator(".plate-workspace")).to_be_visible()
        await check_metadata_layout(page, width)
        for key, value in values.items():
            await expect(meta.locator("#" + key)).to_have_value(value)
        await expect(page.locator(".plate-settings #tname,.plate-settings #category,.plate-settings #sub,"
                                  ".plate-settings #bind,.plate-settings #maxChars,.plate-settings #maxLines,"
                                  ".plate-settings #required")).to_have_count(0)
        for label in ("图层X", "图层Y", "图层宽", "图层高", "最多字数", "最多行数", "绑定客户字段", "必留槽位"):
            control = properties.get_by_label(label, exact=True)
            await expect(control).to_be_visible()
            bounds = await control.bounding_box()
            assert 0 <= bounds["x"] and bounds["x"] + bounds["width"] <= width + 1, (width, label, bounds)

        await choice("L01").click()
        await edit_layer(44, 3, "产品亮点", True)
        await choice("L02").click()
        await expect_layer(29, 2, "课程名称", False)
        await edit_layer(18, 1, "适合年级", False)
        await choice("BG").click()
        await expect(properties.get_by_label("图层X", exact=True)).to_be_disabled()
        await choice("L01").click()
        await expect_layer(44, 3, "产品亮点", True)
        await thumb(2).click()
        await choice("L01").click()
        await expect_layer(25, 2, "", False)
        await edit_layer(68, 4, "课程安排", True)
        await thumb(1).click()
        await choice("L02").click()
        await expect_layer(18, 1, "适合年级", False)
        values["tname"] = "期中复习图文 · 定稿"
        await meta.locator("#tname").fill(values["tname"])
        await page.locator('[data-action="saveTemplate"]').click()
        await page.wait_for_url("**/#template/saved")
        submitted = workspace.saves[0]["item"]
        assert len(workspace.saves) == 1
        assert (submitted["name"], submitted["category"], submitted["sub"]) == tuple(values.values())
        pages = submitted["pages"]
        assert [p["sourcePage"] for p in pages] == [0, 1]
        expected = [
            ((44, 3, "产品亮点", True), (18, 1, "适合年级", False)),
            ((68, 4, "课程安排", True), (29, 2, "课程名称", False)),
        ]
        for p, expected_layers in zip(pages, expected):
            for ident, attrs in zip(("L01", "L02"), expected_layers):
                assert tuple(p["layers"][ident][k] for k in ("maxChars", "maxLines", "customerField", "required")) == attrs
        # A reload proves the read path does not depend on the just-edited client draft.
        await page.reload()
        await check_metadata_layout(page, width)
        for key, value in values.items():
            await expect(meta.locator("#" + key)).to_have_value(value)
        for i, expected_layers in enumerate(expected, 1):
            await thumb(i).click()
            for ident, attrs in zip(("L01", "L02"), expected_layers):
                await choice(ident).click()
                await expect_layer(*attrs)
        assert not workspace.unexpected and not errors, (workspace.unexpected, errors)
    finally:
        await context.close()


async def main():
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(channel="chrome", headless=True)
        for width in (1440, 1024, 390):
            await check(browser, width)
        await browser.close()
    print("通过：1440、1024、390 像素视口的顶部字段与图层配置、两页四层独立编辑和保存重载。")


if __name__ == "__main__":
    asyncio.run(main())
