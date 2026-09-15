"""inspect_search.py: 勘察 51job 搜索结果页（看真实 DOM + 是否登录态）"""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


async def main():
    from lib.login import new_logged_in_context
    from playwright.async_api import async_playwright

    storage = Path(r"D:\resume-crawler\storage_state.json")

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=False, slow_mo=100)
        try:
            context = await browser.new_context(storage_state=str(storage))
            page = await context.new_page()

            # 1. 先打开 ehire 看看是否登录
            print("=== 1. 打开 ehire 首页看是否登录 ===")
            await page.goto("https://ehire.51job.com/", wait_until="domcontentloaded")
            await asyncio.sleep(3)
            print(f"  URL: {page.url}")
            has_logout = await page.locator("text=退出").count()
            print(f"  '退出'按钮数: {has_logout}")

            # 2. 抓搜索结果页
            print("\n=== 2. 打开搜索结果页 ===")
            url = "https://ehire.51job.com/Candidate/SearchJobs?keyword=抖音运营&workLocation=武汉"
            print(f"  URL: {url}")
            await page.goto(url, wait_until="domcontentloaded")
            await asyncio.sleep(5)
            print(f"  实际 URL: {page.url}")
            print(f"  标题: {await page.title()}")

            # 3. 关键元素统计
            print("\n=== 3. 关键元素统计 ===")
            for sel in [
                ".item.resume-card",
                ".resume-card",
                "[class*='resume-card']",
                "[class*='item']",
                "div[class*='card']",
                ".talent-list",
                "[class*='talent']",
                ".search-result",
                "[class*='search-result']",
            ]:
                cnt = await page.locator(sel).count()
                print(f"  {sel!r}: count={cnt}")

            # 4. body text 前 500 字符
            body = (await page.locator("body").text_content() or "")[:500]
            print(f"\n=== 4. body text 前 500 字 ===\n  {body!r}")

            # 5. 截图
            shot = Path(r"D:\简历信息\pipeline\search_result.png")
            shot.parent.mkdir(parents=True, exist_ok=True)
            await page.screenshot(path=str(shot), full_page=True)
            print(f"\n=== 5. 截图: {shot} ===")

            # 6. 等 5 秒再 dump 一次（看异步加载）
            print("\n=== 6. 等 5 秒再看卡片数 ===")
            await asyncio.sleep(5)
            for sel in [".item.resume-card", ".resume-card", "[class*='item']", "[class*='card']"]:
                cnt = await page.locator(sel).count()
                print(f"  {sel!r}: count={cnt}")

        finally:
            await browser.close()


if __name__ == "__main__":
    asyncio.run(main())