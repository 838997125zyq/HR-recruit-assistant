"""inspect_51job_login_step3.py: 找'获取验证码'按钮"""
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

        # 点短信登录
        await page.locator("text=短信登录").first.click()
        await asyncio.sleep(2)

        # 找所有含"验证"文字的可见元素
        print("=== 1. 找'获取验证码'相关元素 ===")
        for text in ["获取验证码", "发送验证码", "获取动态码", "获取手机验证码", "获取"]:
            count = await page.locator(f"text={text}").count()
            print(f"  text={text!r}: count={count}")

        # 找带'获'字的 div/span/button
        print("\n=== 2. 找含'码'/'验证'的所有可见文字 ===")
        all_texts = await page.evaluate("""
            () => {
                const out = [];
                document.querySelectorAll('*').forEach(el => {
                    if (el.children.length === 0) {
                        const t = (el.textContent || '').trim();
                        if (t && t.length < 30 && /验证|获取|发送|动态/.test(t)) {
                            out.push({tag: el.tagName, text: t, cls: el.className});
                        }
                    }
                });
                return out;
            }
        """)
        for t in all_texts:
            print(f"  {t}")

        # 输入手机号后再勘察
        print("\n=== 3. 输入手机号后看变化 ===")
        phone_input = page.locator("input[placeholder='手机号']").first
        await phone_input.fill("13800000000")
        await asyncio.sleep(1)

        all_texts2 = await page.evaluate("""
            () => {
                const out = [];
                document.querySelectorAll('*').forEach(el => {
                    if (el.children.length === 0) {
                        const t = (el.textContent || '').trim();
                        if (t && t.length < 30 && /验证|获取|发送|动态|秒/.test(t)) {
                            out.push({tag: el.tagName, text: t, cls: el.className});
                        }
                    }
                });
                return out;
            }
        """)
        for t in all_texts2:
            print(f"  {t}")

        await browser.close()


if __name__ == "__main__":
    asyncio.run(main())