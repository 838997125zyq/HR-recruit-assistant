"""inspect_51job_login_step2.py: 点'短信登录' tab 后再勘察"""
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

        await page.goto("https://ehire.51job.com/", wait_until="domcontentloaded")
        await asyncio.sleep(3)

        print("=== 1. 点 '短信登录' tab ===")
        sms_tab = page.locator("text=短信登录").first
        await sms_tab.click()
        await asyncio.sleep(2)

        print("\n=== 2. 当前所有 input ===")
        inputs = await page.locator("input").all()
        for i, inp in enumerate(inputs):
            try:
                t = await inp.get_attribute("type")
                n = await inp.get_attribute("name")
                p_attr = await inp.get_attribute("placeholder")
                cls = await inp.get_attribute("class")
                visible = await inp.is_visible()
                outer = await inp.evaluate("el => el.outerHTML")
                if visible:
                    print(f"  [VISIBLE {i}] type={t!r} name={n!r} placeholder={p_attr!r} class={cls!r}")
                    print(f"           HTML: {outer[:200]}")
            except Exception as e:
                print(f"  [{i}] error: {e}")

        print("\n=== 3. 当前所有 button（visible）===")
        btns = await page.locator("button").all()
        for i, btn in enumerate(btns):
            try:
                t = (await btn.text_content() or "").strip()
                visible = await btn.is_visible()
                if visible and t:
                    print(f"  [{i}] text={t!r}")
            except Exception:
                pass

        print("\n=== 4. 截图（点短信登录后）===")
        screenshot = Path(r"D:\简历信息\pipeline\51job_sms_login.png")
        await page.screenshot(path=str(screenshot), full_page=True)
        print(f"  {screenshot}")

        # 5. 完整 body text（短）
        body = await page.locator("body").text_content()
        # 找含"手机"/"验证码"/"登录"的文字块
        if body:
            print("\n=== 5. 关键文字块 ===")
            for line in body.split("\n"):
                line = line.strip()
                if any(kw in line for kw in ["手机", "验证码", "登录", "获取", "动态码", "发送"]):
                    if len(line) < 50 and line:
                        print(f"  • {line!r}")

        await browser.close()


if __name__ == "__main__":
    asyncio.run(main())