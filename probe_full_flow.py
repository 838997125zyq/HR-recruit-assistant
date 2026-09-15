"""完整测试：设置 selectJob → 搜索 → 进详情 → Hi 是否使用正确岗位"""
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from playwright.async_api import async_playwright
from lib.logger import setup_logger

log = setup_logger()

SEARCH_URL = "https://ehire.51job.com/Revision/talent/search"


async def main():
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=False)
        ctx = await browser.new_context(storage_state="D:/resume-crawler/storage_state.json")
        page = await ctx.new_page()

        # 1. 打开搜索页
        await page.goto(SEARCH_URL, wait_until="domcontentloaded")
        await asyncio.sleep(4)
        if "/login" in page.url:
            log.error("登录过期")
            await browser.close()
            return

        # 2. 当前 selectJob
        before = await page.evaluate("JSON.stringify(document.querySelector('.talent-search-container').__vue__.$data.selectJob)")
        log.info(f"before selectJob: {before}")

        # 3. 切换岗位为 B2B采销经理
        r = await page.evaluate("""() => {
            const vm = document.querySelector('.talent-search-container').__vue__;
            const sub = vm.$data.subscribesList[0];  // B2B采销经理
            if (!sub) return {ok: false};
            vm.$data.selectJob = {
                jobid: sub.last_search_jobid || '',
                jobname: sub.last_search_job_name || sub.title || '',
                funtypeKeyword: sub.keyword || '',
            };
            const ev = new CustomEvent('position-changed', {bubbles: true});
            document.querySelector('.talent-search-container').dispatchEvent(ev);
            return {
                ok: true,
                target: sub.title,
                newJob: JSON.stringify(vm.$data.selectJob),
                jobid: sub.last_search_jobid,
            };
        }""")
        log.info(f"set selectJob -> {json.dumps(r, ensure_ascii=False)}")

        # 4. 等 2 秒看是否有网络请求
        await asyncio.sleep(2)

        after = await page.evaluate("JSON.stringify(document.querySelector('.talent-search-container').__vue__.$data.selectJob)")
        log.info(f"after 2s selectJob: {after}")

        # 5. 检查搜索输入框的关键词是否变了
        kw = await page.evaluate("""() => {
            const inp = document.querySelector('.talent_search_keywords_input input');
            return inp ? inp.placeholder : 'not found';
        }""")
        log.info(f"keyword placeholder: {kw}")

        # 6. 监控网络请求
        api_calls = []
        page.on("response", lambda resp: api_calls.append({
            "url": resp.url[:120],
            "status": resp.status,
        }))

        # 7. 试搜索一个已知 userid
        test_userid = "6883395"  # 一个候选人的 userid
        log.info(f"搜索 userid: {test_userid}")

        # 填 userid
        await page.evaluate("""(uid) => {
            const inputs = Array.from(document.querySelectorAll('input.el-input__inner'));
            for (const inp of inputs) {
                const ph = inp.getAttribute('placeholder') || '';
                if (!ph.includes('姓名') && !ph.includes('期望') && !ph.includes('性别')
                    && !ph.includes('求职状态') && !ph.includes('请输入') && ph.length > 1) {
                    const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;
                    setter.call(inp, uid);
                    inp.dispatchEvent(new Event('input', { bubbles: true }));
                    inp.dispatchEvent(new Event('change', { bubbles: true }));
                    return;
                }
            }
        }""", test_userid)
        await asyncio.sleep(0.5)

        # 点搜索
        await page.evaluate("""() => {
            const btns = Array.from(document.querySelectorAll('button.el-button--primary'));
            for (const b of btns) {
                if ((b.innerText||'').trim() === '搜索') { b.click(); return; }
            }
        }""")
        await asyncio.sleep(4)

        # 8. 看搜索结果
        results = await page.evaluate("""() => {
            const rows = document.querySelectorAll('[class*="resume"]');
            return {count: rows.length, first5: Array.from(rows).slice(0,5).map(r => ({
                text: (r.innerText||'').trim().slice(0, 100),
                cls: (r.className||'').slice(0, 80),
            }))};
        }""")
        log.info(f"search results: {json.dumps(results, ensure_ascii=False)[:500]}")

        # 9. 看网络请求（最后10个）
        log.info(f"API calls (last 10):")
        for call in api_calls[-10:]:
            log.info(f"  {call['status']} {call['url']}")

        # 10. 截图
        await page.screenshot(path="D:/简历信息/_probe_search_result.png")
        log.info("截图保存")

        log.warning("浏览器保持打开，请观察：1) 岗位是否已切到B2B采销经理 2) 搜索框关键词 3) 搜索结果")
        await asyncio.sleep(120)
        await browser.close()


if __name__ == "__main__":
    asyncio.run(main())