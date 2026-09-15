"""inspect_51job_login.py: 勘察 51job 登录页真实 DOM"""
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

        print("=== 1. 打开 51job ehire 首页 ===")
        await page.goto("https://ehire.51job.com/", wait_until="domcontentloaded")
        await asyncio.sleep(3)
        print(f"  URL: {page.url}")
        print(f"  Title: {await page.title()}")

        print("\n=== 2. 找登录入口 ===")
        for sel in ["text=登录", "text=短信登录", ".login", "#login", "[class*=login]"]:
            try:
                count = await page.locator(sel).count()
                if count > 0:
                    print(f"  ✅ {sel}: count={count}")
            except Exception as e:
                pass

        print("\n=== 3. 当前页面所有 input 元素 ===")
        inputs = await page.locator("input").all()
        for i, inp in enumerate(inputs):
            try:
                t = await inp.get_attribute("type")
                n = await inp.get_attribute("name")
                p = await inp.get_attribute("placeholder")
                cls = await inp.get_attribute("class")
                visible = await inp.is_visible()
                print(f"  [{i}] type={t!r} name={n!r} placeholder={p!r} class={cls!r} visible={visible}")
            except Exception as e:
                print(f"  [{i}] error: {e}")

        print("\n=== 4. 当前页面所有 button ===")
        btns = await page.locator("button").all()
        for i, btn in enumerate(btns[:10]):
            try:
                t = (await btn.text_content() or "").strip()
                visible = await btn.is_visible()
                if visible and t:
                    print(f"  [{i}] text={t!r}")
            except Exception:
                pass

        print("\n=== 5. 尝试找带'登录'文字的元素 ===")
        for text in ["短信登录", "密码登录", "扫码登录", "登录", "手机动态码登录"]:
            try:
                count = await page.locator(f"text={text}").count()
                if count > 0:
                    print(f"  ✅ text={text!r}: count={count}")
            except Exception:
                pass

        print("\n=== 6. 截图保存 ===")
        screenshot = Path(r"D:\简历信息\pipeline\51job_login_page.png")
        screenshot.parent.mkdir(parents=True, exist_ok=True)
        await page.screenshot(path=str(screenshot), full_page=True)
        print(f"  {screenshot}")

        await browser.close()


if __name__ == "__main__":
    asyncio.run(main())