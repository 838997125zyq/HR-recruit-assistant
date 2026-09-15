"""直接测试 step6 的 goto_detail 流程：岗位切换 → 填userid → 搜索 → 进详情"""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from lib.config_loader import load_config
from lib.login import login_51job, new_logged_in_context
from lib.logger import setup_logger
from lib.scraper import select_job

log = setup_logger()

SEARCH_URL = "https://ehire.51job.com/Revision/talent/search"
TEST_USERID = "6883395"  # 已知候选人
TEST_POSITION = "电商运营(天猫)"  # 目标岗位（匹配下拉框里的"高级电子商务运营主管"或类似）


async def ensure_logged_in(cfg, max_retries=3):
    """如果 storage_state 过期则重新登录"""
    from playwright.async_api import async_playwright
    storage_path = "D:/resume-crawler/storage_state.json"

    for attempt in range(max_retries):
        async with async_playwright() as p:
            test_b = await p.chromium.launch(headless=True)
            test_ctx = await test_b.new_context(storage_state=storage_path)
            test_page = await test_ctx.new_page()
            await test_page.goto(SEARCH_URL, wait_until="domcontentloaded")
            await asyncio.sleep(3)
            expired = "/login" in test_page.url
            await test_b.close()

        if not expired:
            log.info("storage_state 有效")
            return

        log.warning(f"storage_state 过期（第 {attempt+1}/{max_retries} 次），重新登录")
        phone = cfg.get("51job_account", {}).get("phone", "13800000000")
        ok = await login_51job(phone, storage_path)
        if ok:
            log.info("重新登录成功")
            return

    raise RuntimeError("登录失败")


async def main():
    cfg = load_config()
    await ensure_logged_in(cfg)

    browser, context, page, pw = await new_logged_in_context()

    try:
        # === 1. 打开搜索页 ===
        await page.goto(SEARCH_URL, wait_until="domcontentloaded", timeout=30000)
        await asyncio.sleep(3)
        if "/Revision/login" in page.url:
            raise RuntimeError("登录态过期")

        # === 2. 查看当前岗位 ===
        current = await page.evaluate("""
            () => {
                const el = document.querySelector('.cur_selected_job_tag_jobname');
                return el ? (el.textContent || '').trim() : 'not found';
            }
        """)
        log.info(f"切换前岗位: {current!r}")

        # === 3. 切换岗位 ===
        log.info(f"目标岗位: {TEST_POSITION!r}")
        ok = await select_job(page, TEST_POSITION)
        log.info(f"select_job 结果: {ok}")

        await asyncio.sleep(1.5)

        # === 4. 验证 UI 岗位标签 ===
        after = await page.evaluate("""
            () => {
                const el = document.querySelector('.cur_selected_job_tag_jobname');
                return el ? (el.textContent || '').trim() : 'not found';
            }
        """)
        log.info(f"切换后岗位标签: {after!r}")

        # === 5. Vue selectJob ===
        vue_sj = await page.evaluate("""
            () => {
                const tsc = document.querySelector('.talent-search-container');
                const vm = tsc && tsc.__vue__;
                return vm && vm.$data ? JSON.stringify(vm.$data.selectJob) : 'no vm';
            }
        """)
        log.info(f"Vue selectJob: {vue_sj[:300]}")

        # === 6. 填 userid ===
        fill_result = await page.evaluate("""
            (uid) => {
                const inputs = Array.from(document.querySelectorAll('input.el-input__inner'));
                for (const inp of inputs) {
                    const ph = inp.getAttribute('placeholder') || '';
                    if (!ph.includes('姓名') && !ph.includes('期望') && !ph.includes('性别')
                        && !ph.includes('求职状态') && !ph.includes('请输入') && ph.length > 1) {
                        const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;
                        setter.call(inp, uid);
                        inp.dispatchEvent(new Event('input', { bubbles: true }));
                        inp.dispatchEvent(new Event('change', { bubbles: true }));
                        return { ok: true, placeholder: ph };
                    }
                }
                return { ok: false };
            }
        """, TEST_USERID)
        log.info(f"填 userid 结果: {fill_result}")
        await asyncio.sleep(0.5)

        # === 7. 点搜索按钮 ===
        clicked = await page.evaluate("""
            () => {
                const btns = Array.from(document.querySelectorAll('button'));
                for (const b of btns) {
                    if ((b.innerText||'').trim() === '搜索' && !b.disabled) { b.click(); return true; }
                }
                return false;
            }
        """)
        log.info(f"搜索按钮已点击: {clicked}")
        await asyncio.sleep(4)

        # === 8. 检查搜索结果 ===
        results = await page.evaluate("""
            () => {
                const cards = document.querySelectorAll('.item.resume-card');
                return {
                    count: cards.length,
                    first: cards.length > 0 ? (cards[0].innerText||'').trim().slice(0, 200) : 'none',
                };
            }
        """)
        log.info(f"搜索结果: {results}")

        # === 9. 截图 ===
        await page.screenshot(path=str(Path(r"D:\简历信息\_test_goto_detail.png")))
        log.info("截图已保存")

        log.warning("浏览器保持 60 秒供检验")
        await asyncio.sleep(60)

    finally:
        await browser.close()
        await pw.stop()


if __name__ == "__main__":
    asyncio.run(main())