"""打开 51job 登录页，让你手动登录，然后保存 storage_state"""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from playwright.async_api import async_playwright
from lib.config_loader import load_config
from lib.login import prepare_sms_login
from lib.logger import setup_logger

log = setup_logger()
STORAGE_PATH = Path(__file__).resolve().parent / "storage_state.json"


async def main():
    cfg = load_config()
    phone = cfg.get("51job_account", {}).get("phone", "13800000000")
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=False, slow_mo=100)
        context = await browser.new_context()
        page = await context.new_page()
        await page.goto("https://ehire.51job.com/Revision/login", wait_until="domcontentloaded")
        await asyncio.sleep(2)

        ok = await prepare_sms_login(page, phone)
        if ok:
            log.warning("⚠️ 已自动填写手机号并点击获取验证码，请在浏览器中完成滑块/短信登录")
        else:
            log.warning("⚠️ 请在浏览器中手动完成 51job 登录")
        log.warning("   登录成功后回到控制台按回车...")
        input("登录成功后按回车: ")

        await context.storage_state(path=str(STORAGE_PATH))
        log.info(f"✅ storage_state 已保存: {STORAGE_PATH}")
        await asyncio.sleep(2)
        await browser.close()


if __name__ == "__main__":
    asyncio.run(main())