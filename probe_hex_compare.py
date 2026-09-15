"""对比：目标岗位字符串 vs DOM中实际文本的字节级差异"""
import asyncio, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))

from playwright.async_api import async_playwright
from lib.logger import setup_logger
log = setup_logger()

STORAGE = "D:/resume-crawler/storage_state.json"
SEARCH_URL = "https://ehire.51job.com/Revision/talent/search"

# 逐个测试下拉选项
TEST_JOBS = ["销售经理", "运营主管", "店长", "采购专员", "销售员", "客服专员"]


async def main():
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=False)
        try:
            ctx = await browser.new_context(storage_state=STORAGE)
            page = await ctx.new_page()
            await page.goto(SEARCH_URL, wait_until="domcontentloaded")
            await asyncio.sleep(3)

            if "/login" in page.url:
                log.warning("登录过期，请手动登录...")
                for _ in range(300):
                    await asyncio.sleep(1)
                    if "/login" not in page.url:
                        break
                await ctx.storage_state(path=STORAGE)

            # 展开下拉
            await page.locator('.cur_selected_job_tag_content').first.click()
            await asyncio.sleep(1.5)

            # 读选项及原始 hex
            opts = await page.evaluate("""
                () => {
                    const items = document.querySelectorAll('.job-item .job-item-name');
                    return Array.from(items).map(el => {
                        const text = (el.textContent || '').trim();
                        const hex = Array.from(text).map(c => c.charCodeAt(0).toString(16)).join(' ');
                        return { text, hex, len: text.length };
                    });
                }
            """)
            log.info("=== 下拉选项的 hex 编码 ===")
            for opt in opts:
                if opt['text']:
                    log.info(f"  text='{opt['text']}' len={opt['len']} hex={opt['hex']}")

            # 测试每个目标
            log.info("\n=== 匹配测试 ===")
            for target in TEST_JOBS:
                target_hex = ' '.join(hex(ord(c)) for c in target)
                found = False
                for opt in opts:
                    if opt['text'] == target or target in opt['text'] or opt['text'] in target:
                        found = True
                        break
                log.info(f"  target='{target}' hex={target_hex} → {'匹配' if found else '不匹配'}")

            await page.screenshot(path=str(Path(r"D:\简历信息\_probe_hex_compare.png")))
            log.warning("浏览器保持 60 秒供观察")
            await asyncio.sleep(60)
        finally:
            await browser.close()

asyncio.run(main())