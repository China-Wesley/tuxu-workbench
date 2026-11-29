"""Display interleaved card agents in one studio conversation, with no live providers."""
import asyncio
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from playwright.async_api import async_playwright, expect


WEB = Path(__file__).resolve().parents[2] / "web"
PARENT = "parent-session"
STAMP = "2026-11-29T11:15:00Z"


async def check(browser):
    jobs = []
    for i, key in enumerate("abc"):
        jobs.append(dict(id=key, slot=i, sessionId=PARENT, drawId="batch", status="planning",
                         events=[], progress="正在选模板"))
    old = dict(id="old-card", drawId="old", sessionId=PARENT, slot=0, status="no_match",
               progress="未匹配到模板", events=[])
    state = dict(jobs=jobs+[old], sessions=[dict(id=PARENT, title="一次三卡", created=STAMP)],
                 draws=[dict(id="batch", sessionId=PARENT, jobIds=list("abc"), cardExecution="subagents"),
                        dict(id="old", sessionId=PARENT, jobIds=["old-card"])],
                 customers=[], templates=[], materials=[], records=[], messages=[])
    events = []

    def event(task, run, text):
        events.append(dict(id=len(events)+1, at=STAMP, task=task, run=run, text=text, kind="start"))

    async def serve(route):
        url = urlsplit(route.request.url)
        path = url.path
        assert url.hostname == "localhost" and route.request.method == "GET", route.request.url
        if path in {"/", "/app.js", "/style.css"}:
            return await route.fulfill(path=WEB / (path.lstrip("/") or "index.html"))
        if path == "/api/workspace/state":
            return await route.fulfill(json=state)
        if path == f"/api/workspace/sessions/{PARENT}/events":
            after = int(parse_qs(url.query)["after"][0])
            return await route.fulfill(json=dict(events=events[after:], next=len(events), hasMore=False))
        if path == "/api/workspace/jobs/b":
            return await route.fulfill(json=jobs[1])
        if path == "/api/engines":
            return await route.fulfill(json={})
        await route.abort()

    page = await browser.new_page()
    errors = []
    page.on("pageerror", lambda err: errors.append(str(err)))
    await page.route("**/*", serve)
    await page.goto(f"http://localhost:39871/#studio/{PARENT}/batch")
    await expect(page.locator(".session-list button")).to_have_count(1)
    await expect(page.locator(".task-line")).to_have_count(3)
    await expect(page.locator(".proof-card")).to_have_count(0)

    event("agents:batch", "dispatch", "开始派发")
    event("image:b:p2", "b-image", "已启动配图")
    event("draft:a", "a-draft", "开始备稿")
    for slot, stage, progress in [(0, "drafting", "正在写标题"), (1, "imaging", "第 2/4 页 · 正在生成")]:
        job = jobs[slot]
        job.update(status=stage, templateName=f"模板 {slot}", progress=progress,
                   cardAgent=dict(threadId=f"child-thread-{job['id']}", parentThreadId=PARENT),
                   events=[dict(status=stage, progress=progress, at=STAMP)])
    jobs[1].update(pageProgress=dict(completed=1, total=4), imageReceipt=dict(image="/first-page"))
    jobs[2]["cardAgent"] = dict(threadId="child-thread-c", parentThreadId=PARENT)
    await page.evaluate("poll(true)")

    await expect(page.locator(".proof-card")).to_have_count(2)
    for job in jobs[:2]:
        card = page.locator(f'.proof-card[data-job="{job["id"]}"]')
        await expect(card.locator(".card-agent-receipt")).to_have_attribute("title", "子 Agent 线程 "+job["cardAgent"]["threadId"])
        await expect(card).to_contain_text(job["progress"])
    await expect(page.locator('.proof-card[data-job="b"] .card-stages .current')).to_have_text("制图")
    await expect(page.locator('.task-line[data-job="c"] .card-agent-receipt')).to_have_attribute("title", "子 Agent 线程 child-thread-c")
    for run, title in [("dispatch", "分派子 Agent"), ("a-draft", "A 卡 · 单卡备稿"), ("b-image", "B 卡 · 生成配图 · 第 2 页")]:
        turn = page.locator(f'.cli-turn[data-run="{run}"]')
        await expect(turn.locator(".cli-turn-title")).to_have_text(title)
        if run != "dispatch":
            await expect(turn.locator(".cli-turn-origin")).to_have_text("子 Agent")

    await page.locator('.proof-card[data-job="b"] [data-action="job"]').click()
    history = page.locator("#modal .card-agent-history")
    await expect(history).to_contain_text("child-thread-b")
    await expect(history).to_contain_text(PARENT)
    await expect(history).to_contain_text("第 2/4 页")
    await expect(history).not_to_contain_text("child-thread-a")
    await page.locator('#modal [data-action="close"]').click()
    jobs[2].update(templateName="模板 C", status="drafting", progress="正在核对客户事实")
    await page.evaluate("poll(true)")
    await expect(page.locator(".proof-card")).to_have_count(3)
    await expect(page.locator('.proof-card[data-job="c"]')).to_contain_text("正在核对客户事实")
    await page.goto(f"http://localhost:39871/#studio/{PARENT}/old")
    await expect(page.locator('.task-line[data-job="old-card"]')).to_contain_text("未匹配到模板")
    await expect(page.locator('.task-line[data-job="old-card"] button')).to_have_count(0)
    await expect(page.locator(".proof-card")).to_have_count(0)
    assert not errors, errors
    await page.close()


async def main():
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(channel="chrome", headless=True)
        try:
            await check(browser)
        finally:
            await browser.close()
    print("通过：父会话、并行卡片回执和进度、选模前后状态、跨卡日志及本卡详情。")


if __name__ == "__main__":
    asyncio.run(main())
