"""preflight.py: 检查 storage_state.json 是否有效"""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


async def main():
    from lib.config_loader import load_config
    from playwright.async_api import async_playwright

    cfg = load_config()
    storage = Path(cfg.get("playwright", {}).get(
        "storage_state_path", r"D:\resume-crawler\storage_state.json"
    ))

    print(f"📂 storage_state 路径: {storage}")
    if not storage.exists():
        print("❌ 不存在；请先跑 python lib/login.py")
        sys.exit(1)

    print(f"   大小: {storage.stat().st_size} bytes")

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        try:
            context = await browser.new_context(storage_state=str(storage))
            page = await context.new_page()
            await page.goto("https://ehire.51job.com/Candidate/SearchJobs?keyword=test", wait_until="domcontentloaded")
            await asyncio.sleep(3)

            # 检查是否被踢到登录页
            url = page.url
            title = await page.title()
            print(f"\n  URL: {url}")
            print(f"  Title: {title}")

            # 找"退出"按钮
            try:
                count = await page.locator("text=退出").count()
                if count > 0:
                    print("  ✅ 已登录（找到'退出'按钮）")
                    sys.exit(0)
            except Exception:
                pass

            # 找"短信登录"按钮
            try:
                count = await page.locator("text=短信登录").count()
                if count > 0:
                    print("  ❌ 未登录（看到'短信登录'按钮）；请重新跑 python lib/login.py")
                    sys.exit(2)
            except Exception:
                pass

            print("  ⚠️ 状态不明；可能 session 过期或页面改版")
            sys.exit(3)
        finally:
            await browser.close()


if __name__ == "__main__":
    asyncio.run(main())