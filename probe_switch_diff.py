"""强制验证 DOM 岗位切换：从当前岗位切到另一个不同岗位"""
import asyncio, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))

from playwright.async_api import async_playwright
from lib.logger import setup_logger
from lib.scraper import select_job
log = setup_logger()

STORAGE = "D:/resume-crawler/storage_state.json"
SEARCH_URL = "https://ehire.51job.com/Revision/talent/search"
# 从当前岗位强行切到另一个不同岗位
NEW_JOB = "店长"   # 下拉框里精确存在的岗位（hex已验证）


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
                log.info("storage_state 已保存")

            # 1. 切换前岗位
            before = await page.evaluate("() => document.querySelector('.cur_selected_job_tag_jobname')?.textContent?.trim() || '?'")
            log.info(f"切换前：{before}")

            # 2. 执行 DOM 切换
            log.info(f"目标岗位：{NEW_JOB}")
            ok = await select_job(page, NEW_JOB)
            await asyncio.sleep(1.5)

            # 3. 切换后 UI 标签
            after_ui = await page.evaluate("() => document.querySelector('.cur_selected_job_tag_jobname')?.textContent?.trim() || '?'")
            log.info(f"切换后 UI 标签：{after_ui}")

            # 4. Vue selectJob
            vue = await page.evaluate("""
                () => {
                    const vm = document.querySelector('.talent-search-container')?.__vue__;
                    return vm?.$data?.selectJob ? JSON.stringify({jobname: vm.$data.selectJob.jobname, jobid: vm.$data.selectJob.jobid}) : 'no vm';
                }
            """)
            log.info(f"Vue selectJob：{vue}")

            # 5. 截图
            await page.screenshot(path=str(Path(r"D:\简历信息\_probe_switch_diff.png")))
            log.info("截图已保存")

            label = "✅ 测试通过" if after_ui == NEW_JOB else "❌ 测试失败"
            log.warning(f"{label} - UI标签: {before} → {after_ui}")
            log.warning("浏览器保持 60 秒供观察")
            await asyncio.sleep(60)
        finally:
            await browser.close()

asyncio.run(main())