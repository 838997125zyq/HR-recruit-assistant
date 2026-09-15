"""快速探测：用 DOM 交互方式切换岗位，验证 UI 标签是否更新"""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from lib.config_loader import load_config
from lib.login import new_logged_in_context
from lib.logger import setup_logger

log = setup_logger()

TARGET_JOB = "B2B采销经理"


async def main():
    cfg = load_config()
    browser, context, page, pw = await new_logged_in_context()

    try:
        await page.goto(
            "https://ehire.51job.com/Revision/talent/search",
            wait_until="domcontentloaded", timeout=30000)
        await asyncio.sleep(4)
        if "/Revision/login" in page.url:
            raise RuntimeError("登录态过期")

        # 1. 读取当前岗位
        current = await page.evaluate("""
            () => {
                const el = document.querySelector('.cur_selected_job_tag_jobname');
                return el ? (el.textContent || '').trim() : 'not found';
            }
        """)
        log.info(f"当前岗位: {current!r}")

        # 2. 查看下拉触发器是否存在
        trigger_exists = await page.evaluate("""
            () => {
                const el = document.querySelector('.cur_selected_job_tag_content');
                return !!el;
            }
        """)
        log.info(f"下拉触发器 .cur_selected_job_tag_content 存在: {trigger_exists}")

        # 3. 查看下拉面板是否存在
        dropdown_exists = await page.evaluate("""
            () => {
                const el = document.querySelector('.talent_search_select_job_dropdown');
                return !!el;
            }
        """)
        log.info(f"下拉面板 .talent_search_select_job_dropdown 存在: {dropdown_exists}")

        # 4. 截图（展开前）
        await page.screenshot(path=str(Path(r"D:\简历信息\_probe_dom_before.png")))
        log.info("截图: 展开前")

        # 5. 点击触发器展开下拉
        await page.locator('.cur_selected_job_tag_content').first.click()
        await asyncio.sleep(1.5)

        # 6. 截图（展开后）
        await page.screenshot(path=str(Path(r"D:\简历信息\_probe_dom_after.png")))
        log.info("截图: 展开后")

        # 7. 读取下拉选项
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
        log.info(f"下拉选项: {options}")

        # 8. 如果找到选项，点击匹配的
        if options.get("found") and options.get("items"):
            texts = [o["text"] for o in options["items"] if o.get("text")]
            log.info(f"可选岗位: {texts}")

            matched = None
            for t in texts:
                if TARGET_JOB in t or t in TARGET_JOB:
                    matched = t
                    break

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
                log.info(f"点击选项: {clicked}")
                await asyncio.sleep(2)

                # 9. 验证 UI 标签是否更新
                after = await page.evaluate("""
                    () => {
                        const el = document.querySelector('.cur_selected_job_tag_jobname');
                        return el ? (el.textContent || '').trim() : 'not found';
                    }
                """)
                log.info(f"切换后岗位标签: {after!r}")
            else:
                log.warning(f"未找到匹配 {TARGET_JOB!r} 的选项")
        else:
            log.warning("下拉面板中没有选项")

        # 10. 截图（切换后）
        await page.screenshot(path=str(Path(r"D:\简历信息\_probe_dom_after_select.png")))
        log.info("截图: 切换后")

        log.warning("\n浏览器保持 60 秒供观察")
        await asyncio.sleep(60)

    finally:
        await browser.close()
        await pw.stop()


if __name__ == "__main__":
    asyncio.run(main())