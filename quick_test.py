"""极简测试：岗位切换 → 关键词搜索 → 验证流程"""
import asyncio, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))

from playwright.async_api import async_playwright
from lib.logger import setup_logger
log = setup_logger()

SEARCH_URL = "https://ehire.51job.com/Revision/talent/search"
STORAGE = "D:/resume-crawler/storage_state.json"
TARGET_JOB = "店长"
SEARCH_KW = "零售"


async def fill_and_search(page, text: str):
    """填搜索框并点搜索"""
    await page.evaluate("""(txt) => {
        const inputs = document.querySelectorAll('input.el-input__inner');
        for (const inp of inputs) {
            const ph = inp.getAttribute('placeholder') || '';
            if (!ph.includes('姓名') && !ph.includes('期望') && !ph.includes('性别') && !ph.includes('求职状态') && ph.length > 1) {
                const s = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set;
                s.call(inp, txt);
                inp.dispatchEvent(new Event('input', {bubbles: true}));
                inp.dispatchEvent(new Event('change', {bubbles: true}));
                return {ok: true, placeholder: ph};
            }
        }
        return {ok: false};
    }""", text)
    await asyncio.sleep(0.5)
    clicked = await page.evaluate("""() => {
        const btns = document.querySelectorAll('button');
        for (const b of btns) { if ((b.innerText||'').trim()==='搜索' && !b.disabled) { b.click(); return true; } }
        return false;
    }""")
    log.info(f"搜索按钮点击: {clicked}")
    await asyncio.sleep(4)


async def main():
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=False)
        try:
            ctx = await browser.new_context(storage_state=STORAGE)
            page = await ctx.new_page()
            await page.goto(SEARCH_URL, wait_until="domcontentloaded")
            await asyncio.sleep(3)

            cur_url = page.url
            log.info(f"当前 URL: {cur_url}")
            if "/login" in cur_url:
                log.error("storage_state 过期，请在浏览器中登录后按回车")
                for _ in range(300):
                    await asyncio.sleep(1)
                    if "/login" not in page.url:
                        break
                else:
                    log.error("登录超时"); return
                await ctx.storage_state(path=STORAGE)
                log.info("storage_state 已更新")

            # 1. 当前岗位
            cur = await page.evaluate("() => { const el = document.querySelector('.cur_selected_job_tag_jobname'); return el ? (el.textContent||'').trim() : '?' }")
            log.info(f"切换前岗位: {cur}")

            # 2. 展开下拉并选岗
            await page.locator('.cur_selected_job_tag_content').first.click()
            await asyncio.sleep(1.5)

            opts = await page.evaluate("""() => {
                const dd = document.querySelector('.talent_search_select_job_dropdown');
                if (!dd) return [];
                const items = dd.querySelectorAll('.job-item .job-item-name');
                return Array.from(items).map(el => (el.textContent||'').trim());
            }""")
            log.info(f"下拉选项 ({len(opts)}): {opts}")

            matched = None
            for t in opts:
                if TARGET_JOB in t or t in TARGET_JOB:
                    matched = t; break

            if matched:
                await page.evaluate("""(t) => {
                    const items = document.querySelectorAll('.job-item');
                    for (const item of items) {
                        const n = item.querySelector('.job-item-name');
                        if (n && (n.textContent||'').trim() === t) { item.click(); return true; }
                    }
                    for (const item of items) {
                        const n = item.querySelector('.job-item-name');
                        if (n && (n.textContent||'').trim().includes(t)) { item.click(); return true; }
                    }
                    return false;
                }""", matched)
                await asyncio.sleep(1.5)
                after = await page.evaluate("() => { const el = document.querySelector('.cur_selected_job_tag_jobname'); return el ? (el.textContent||'').trim() : '?' }")
                log.info(f"切换后岗位标签: {after}")
            else:
                log.warning(f"下拉中无匹配 {TARGET_JOB}")

            # 3. 填关键词搜索
            await fill_and_search(page, SEARCH_KW)

            # 4. 搜索结果
            cards = await page.evaluate("() => document.querySelectorAll('.item.resume-card').length")
            vue_count = await page.evaluate("""() => {
                const tsc = document.querySelector('.talent-search-container');
                const vm = tsc && tsc.__vue__;
                return vm && vm.$data && vm.$data.itemsForShow ? vm.$data.itemsForShow.length : 0;
            }""")
            log.info(f"搜索结果: DOM卡片={cards}, Vue条数={vue_count}")

            # 5. 截图
            await page.screenshot(path=str(Path(r"D:\简历信息\_quick_test_final.png")))
            log.info("截图保存: D:\\简历信息\\_quick_test_final.png")

            log.warning("浏览器保持 60 秒供验证 - 请观察: 1)岗位标签 2)搜索结果 3)没有登录过期")
            await asyncio.sleep(60)
        finally:
            await browser.close()

asyncio.run(main())