"""开一个登录态浏览器，停在 51job ehire 首页，等用户人工探查 30 分钟"""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from lib.login import new_logged_in_context
from lib.logger import setup_logger

log = setup_logger()


async def main():
    browser, context, page, pw = await new_logged_in_context()
    try:
        await page.goto("https://ehire.51job.com/", wait_until="domcontentloaded", timeout=30000)
        log.info("✅ 浏览器已开，URL=%s", page.url)
        log.warning("⚠️ 浏览器保持 30 分钟，请去找「默认招呼语」设置入口（一般在：账号/系统设置 → 沟通设置 / Hi聊设置）")
        log.warning("⚠️ 找到后回到控制台按 Ctrl+C 关闭即可，或直接关浏览器窗口")
        await asyncio.sleep(1800)
    finally:
        try:
            await browser.close()
        except Exception:
            pass
        await pw.stop()


if __name__ == "__main__":
    asyncio.run(main())
