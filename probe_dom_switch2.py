"""快速探测：用 DOM 交互方式切换岗位（含登录流程）"""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from playwright.async_api import async_playwright
from lib.config_loader import load_config
from lib.logger import setup_logger

log = setup_logger()
TARGET_JOB = "B2B采销经理"


async def login_once(p, storage_path: str):
    """打开可见浏览器让用户登录，保存 storage_state"""
    browser = await p.chromium.launch(headless=False)
    ctx = await browser.new_context()
    page = await ctx.new_page()
    await page.goto("https://ehire.51job.com/Revision/talent/search", wait_until="domcontentloaded")
    await asyncio.sleep(3)
    if "/login" in page.url:
        log.info("请在打开的浏览器中登录...")
        for i in range(300):
            await asyncio.sleep(1)
            if "/login" not in page.url:
                log.info(f"已登录! URL: {page.url}")
                break
        else:
            log.error("登录超时")
            await browser.close()
            return None
    await ctx.storage_state(path=storage_path)
    log.info(f"storage_state saved -> {storage_path}")
    await browser.close()
    return storage_path


async def main():
    storage_path = "D:/resume-crawler/storage_state.json"
    async with async_playwright() as p:
        # 检查登录
        test_b = await p.chromium.launch(headless=True)
        test_ctx = await test_b.new_context(storage_state=storage_path)
        test_page = await test_ctx.new_page()
        await test_page.goto("https://ehire.51job.com/Revision/talent/search", wait_until="domcontentloaded")
        await asyncio.sleep(3)
        expired = "/login" in test_page.url
        await test_b.close()

        if expired:
            log.info("storage_state 过期，需要登录")
            ok = await login_once(p, storage_path)
            if not ok:
                return
        else:
            log.info("storage_state 有效")

        # ---- 正式探测 ----
        browser = await p.chromium.launch(headless=False)
        ctx = await browser.new_context(storage_state=storage_path)
        page = await ctx.new_page()
        await page.goto("https://ehire.51job.com/Revision/talent/search", wait_until="domcontentloaded")
        await asyncio.sleep(4)

        if "/login" in page.url:
            raise RuntimeError("登录态过期")

        # 1. 读取当前岗位
        current = await page.evaluate("""
            () => {
                const el = document.querySelector('.cur_selected_job_tag_jobname');
                return el ? (el.textContent || '').trim() : 'not found';
            }
        """)
        log.info(f"当前岗位: {current!r}")

        # 2. 查看下拉触发器/面板是否存在
        info = await page.evaluate("""
            () => {
                const trigger = !!document.querySelector('.cur_selected_job_tag_content');
                const dropdown = !!document.querySelector('.talent_search_select_job_dropdown');
                // 还看下 selectJob DOM 周围的结构
                const jobTag = document.querySelector('.cur_selected_job_tag');
                const tagHTML = jobTag ? jobTag.outerHTML.slice(0, 2000) : 'not found';
                return { trigger, dropdown, tagHTML };
            }
        """)
        log.info(f"DOM 信息: trigger={info['trigger']} dropdown={info['dropdown']}")
        log.info(f"tag HTML: {info['tagHTML']}")

        # 3. 点击触发器展开下拉
        await page.locator('.cur_selected_job_tag_content').first.click()
        await asyncio.sleep(2)

        # 4. 截图
        await page.screenshot(path=str(Path(r"D:\简历信息\_probe_dom2_after_click.png")))

        # 5. 读取下拉选项
        options = await page.evaluate("""
            () => {
                const dropdown = document.querySelector('.talent_search_select_job_dropdown');
                if (!dropdown) return {found: false, html: ''};
                const items = dropdown.querySelectorAll('.job-item .job-item-name');
                return {
                    found: true,
                    count: items.length,
                    items: Array.from(items).map(el => ({
                        text: (el.textContent || '').trim(),
                    })),
                    html: dropdown.outerHTML.slice(0, 3000),
                };
            }
        """)
        log.info(f"下拉选项: count={options.get('count')} items={[o['text'] for o in options.get('items', []) if o.get('text')]}")

        # 6. 尝试切换
        if options.get("found") and options.get("items"):
            texts = [o["text"] for o in options["items"] if o.get("text")]

            matched = None
            for t in texts:
                if TARGET_JOB in t or t in TARGET_JOB:
                    matched = t
                    break
            if not matched and texts:
                matched = texts[0]  # 第一个

            if matched:
                log.info(f"尝试选择: {matched!r}")
                clicked = await page.evaluate("""
                    (targetText) => {
                        const items = document.querySelectorAll('.job-item');
                        for (const item of items) {
                            const nameEl = item.querySelector('.job-item-name');
                            if (nameEl && (nameEl.textContent || '').trim() === targetText) {
                                item.click();
                                return true;
                            }
                        }
                        for (const item of items) {
                            const nameEl = item.querySelector('.job-item-name');
                            if (nameEl && (nameEl.textContent || '').trim().includes(targetText)) {
                                item.click();
                                return true;
                            }
                        }
                        return false;
                    }
                """, matched)
                log.info(f"点击结果: {clicked}")
                await asyncio.sleep(2)

                after = await page.evaluate("""
                    () => {
                        const el = document.querySelector('.cur_selected_job_tag_jobname');
                        return el ? (el.textContent || '').trim() : 'not found';
                    }
                """)
                log.info(f"切换后岗位标签: {after!r}")

        # 7. 看 Vue data 是否也变了
        vue_selectJob = await page.evaluate("""
            () => {
                const tsc = document.querySelector('.talent-search-container');
                const vm = tsc && tsc.__vue__;
                return vm && vm.$data ? JSON.parse(JSON.stringify(vm.$data.selectJob)) : {};
            }
        """)
        log.info(f"Vue selectJob: {vue_selectJob}")

        log.warning("\n浏览器保持 60 秒供观察")
        await asyncio.sleep(60)
        await browser.close()


if __name__ == "__main__":
    asyncio.run(main())