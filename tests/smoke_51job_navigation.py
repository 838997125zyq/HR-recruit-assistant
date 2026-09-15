"""smoke_51job_navigation.py: 验证 51job 跳转 + DOM 结构

不登录，只检查：
1. 51job ehire 首页是否可达
2. 候选人搜索页 URL 是否能打开
3. 未登录时会跳到登录页
4. 登录页元素是否存在
"""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


async def main():
    from playwright.async_api import async_playwright

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        context = await browser.new_context()
        page = await context.new_page()

        # 1. 51job ehire 首页
        print("=== 测试 1: 51job ehire 首页 ===")
        await page.goto("https://ehire.51job.com/", wait_until="domcontentloaded")
        await asyncio.sleep(2)
        title = await page.title()
        print(f"  Title: {title}")
        print(f"  URL: {page.url}")

        # 2. 候选人搜索页（不登录应跳到登录页）
        print("\n=== 测试 2: 候选人搜索页（未登录）===")
        await page.goto(
            "https://ehire.51job.com/Candidate/SearchJobs?keyword=抖音运营&workLocation=武汉",
            wait_until="domcontentloaded",
        )
        await asyncio.sleep(2)
        print(f"  Title: {await page.title()}")
        print(f"  URL: {page.url}")

        # 3. 截图保存
        screenshot_path = Path(r"D:\简历信息\pipeline\smoke_51job.png")
        screenshot_path.parent.mkdir(parents=True, exist_ok=True)
        await page.screenshot(path=str(screenshot_path), full_page=False)
        print(f"\n  Screenshot: {screenshot_path}")

        # 4. 找登录元素
        print("\n=== 测试 3: 登录页元素 ===")
        for sel in ["text=短信登录", "text=密码登录", "text=登录", "input[type=tel]"]:
            try:
                count = await page.locator(sel).count()
                print(f"  {sel}: count={count}")
            except Exception as e:
                print(f"  {sel}: error={e}")

        # 5. 抓页面 text 摘要（前 2000 字符）
        try:
            body = await page.locator("body").text_content()
            print(f"\n  Body text (前 500 字符): {body[:500] if body else '(empty)'}")
        except Exception as e:
            print(f"  body text error: {e}")

        await browser.close()
        print("\n✅ smoke test done")


if __name__ == "__main__":
    asyncio.run(main())