"""dry_run_login.py: 验证 51job 登录流程的所有选择器（不提交真登录）

走完登录的 8 步流程，但最后不点'立即登录'（避免触发真验证码扣费）。
"""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


async def main():
    from lib.login import (
        CODE_INPUT,
        GEETEST_LOADING,
        GEETEST_SUCCESS,
        LOGIN_BTN,
        LOGOUT_BTN,
        PHONE_INPUT,
        SEND_CODE_BTN,
        SMS_TAB,
        is_logged_in,
    )
    from playwright.async_api import async_playwright

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True, slow_mo=200)
        try:
            context = await browser.new_context()
            page = await context.new_page()

            # 1. 打开登录页
            print("=== Step 1: 打开登录页 ===")
            await page.goto("https://ehire.51job.com/", wait_until="domcontentloaded")
            await asyncio.sleep(3)
            print(f"  URL: {page.url}")
            assert "login" in page.url.lower() or await is_logged_in(page), f"未跳到登录页: {page.url}"

            # 2. 切到短信登录
            print("\n=== Step 2: 切到'短信登录' tab ===")
            await page.locator(SMS_TAB).first.click()
            await asyncio.sleep(1)
            # 验证 PHONE_INPUT 出现
            await page.locator(PHONE_INPUT).first.wait_for(state="visible", timeout=5000)
            print(f"  ✅ 看到 {PHONE_INPUT}")

            # 3. 输入手机号
            print("\n=== Step 3: 输入手机号 ===")
            phone = "13800000000"
            await page.locator(PHONE_INPUT).first.fill(phone)
            val = await page.locator(PHONE_INPUT).first.input_value()
            assert val == phone, f"手机号未填入: {val!r}"
            print(f"  ✅ 已填: {val}")

            # 4. 点'获取验证码'（会触发极验）
            # 注：.primary_span.sent_code 被 Element UI 的 .el-input__suffix-inner 包住，
            # 浏览器拦截检测会认为不可点击，需 force=True 绕过
            print("\n=== Step 4: 点'获取验证码' ===")
            await page.locator(SEND_CODE_BTN).first.click(force=True)
            await asyncio.sleep(2)

            # 5. 检测极验
            has_geetest = await page.locator(GEETEST_LOADING).count() > 0
            has_panel = await page.locator(".geetest_panel").count() > 0
            print(f"  极验 loading={has_geetest}, panel={has_panel}")
            if has_geetest or has_panel:
                print("  ⚠️ 极验滑块出现（dry run 不真解）")
            else:
                print("  ✅ 未触发极验（或已通过）")

            # 6. 验证 CODE_INPUT 存在
            print("\n=== Step 6: 验证 CODE_INPUT ===")
            code_count = await page.locator(CODE_INPUT).count()
            print(f"  CODE_INPUT count: {code_count}")
            assert code_count > 0, "找不到验证码输入框"

            # 7. 模拟填验证码（不点登录）
            print("\n=== Step 7: 模拟填验证码（不点'立即登录'）===")
            await page.locator(CODE_INPUT).first.fill("123456")
            val = await page.locator(CODE_INPUT).first.input_value()
            assert val == "123456"
            print(f"  ✅ 验证码框已填: {val}")

            # 8. 验证 LOGIN_BTN 存在
            print("\n=== Step 8: 验证 LOGIN_BTN ===")
            btn_count = await page.locator(LOGIN_BTN).count()
            print(f"  LOGIN_BTN count: {btn_count}")
            assert btn_count > 0, "找不到'立即登录'按钮"

            # 9. 截图
            screenshot = Path(r"D:\简历信息\pipeline\dry_run_login.png")
            screenshot.parent.mkdir(parents=True, exist_ok=True)
            await page.screenshot(path=str(screenshot), full_page=True)
            print(f"\n  截图: {screenshot}")

            print("\n✅ dry run 全部通过（选择器都对）")
        finally:
            await browser.close()


if __name__ == "__main__":
    asyncio.run(main())