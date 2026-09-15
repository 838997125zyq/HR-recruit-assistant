"""探测 51job 搜索页岗位下拉框 + 找到正确的切换方式"""
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from playwright.async_api import async_playwright

OUT = Path(r"D:\简历信息\_probe_fix_job.json")


async def login_once(p, storage_path: str):
    """打开可见浏览器让用户登录，保存 storage_state"""
    browser = await p.chromium.launch(headless=False)
    ctx = await browser.new_context()
    page = await ctx.new_page()
    await page.goto("https://ehire.51job.com/Revision/talent/search", wait_until="domcontentloaded")
    await asyncio.sleep(3)

    if "/login" in page.url:
        print("[login] 请在打开的浏览器中登录...")
        for i in range(300):
            await asyncio.sleep(1)
            cur = page.url
            if "/login" not in cur:
                print(f"[login] 已登录! URL: {cur}")
                break
        else:
            print("[login] 登录超时")
            await browser.close()
            return None

    await ctx.storage_state(path=storage_path)
    print(f"[login] storage_state saved -> {storage_path}")
    await browser.close()
    return storage_path


async def headless_probe(storage_path: str):
    """用 headless 浏览器探测页面结构"""
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        ctx = await browser.new_context(storage_state=storage_path)
        page = await ctx.new_page()
        await page.goto("https://ehire.51job.com/Revision/talent/search", wait_until="domcontentloaded")
        await asyncio.sleep(4)

        if "/login" in page.url:
            print("[probe] 登录过期")
            await browser.close()
            return None

        out = {}

        # ---- A. Vue 数据 ----
        vue = await page.evaluate("""() => {
            const tsc = document.querySelector('.talent-search-container');
            const vm = tsc.__vue__;
            const d = vm.$data;
            return {
                selectJob: JSON.parse(JSON.stringify(d.selectJob || {})),
                curTab: d.curTab,
                subscribesList: JSON.parse(JSON.stringify(d.subscribesList || [])).map(x => ({
                    id: x.id, title: x.title, keyword: x.keyword,
                    last_search_jobid: x.last_search_jobid,
                    last_search_job_name: x.last_search_job_name,
                })),
            };
        }""")
        out["vue"] = vue

        # ---- B. 点击岗位标签，看下拉菜单 ----
        await page.evaluate("""() => {
            const tag = document.querySelector('.cur_selected_job_tag');
            if (tag) tag.click();
        }""")
        await asyncio.sleep(1.5)

        visible_popups = await page.evaluate("""() => {
            const all = document.querySelectorAll('[class*="popper"], .el-select-dropdown, [class*="dropdown"]');
            const out = [];
            for (const el of all) {
                const style = getComputedStyle(el);
                const r = el.getBoundingClientRect();
                if (style.display !== 'none' && r.width > 0 && r.height > 0) {
                    out.push({
                        cls: (el.className || '').slice(0, 200),
                        rect: {w: r.width|0, h: r.height|0, x: r.x|0, y: r.y|0},
                        html: el.outerHTML.slice(0, 5000),
                    });
                }
            }
            return out;
        }""")
        out["click_popup"] = visible_popups
        print(f"[probe] 点击标签后弹出 {len(visible_popups)} 个可见弹层")

        # ---- C. 没弹出的话，试试 hover ----
        if not visible_popups:
            await page.evaluate("""() => {
                const tag = document.querySelector('.cur_selected_job_tag');
                if (tag) {
                    tag.dispatchEvent(new MouseEvent('mouseenter', {bubbles: true}));
                }
            }""")
            await asyncio.sleep(1.5)
            hover_popups = await page.evaluate("""() => {
                const all = document.querySelectorAll('[class*="popper"], .el-select-dropdown, [class*="dropdown"]');
                const out = [];
                for (const el of all) {
                    const style = getComputedStyle(el);
                    const r = el.getBoundingClientRect();
                    if (style.display !== 'none' && r.width > 0 && r.height > 0) {
                        out.push({
                            cls: (el.className || '').slice(0, 200),
                            rect: {w: r.width|0, h: r.height|0, x: r.x|0, y: r.y|0},
                            html: el.outerHTML.slice(0, 5000),
                        });
                    }
                }
                return out;
            }""")
            out["hover_popup"] = hover_popups
            print(f"[probe] hover 后弹出 {len(hover_popups)} 个可见弹层")

        # ---- D. 截图 ----
        await page.screenshot(path=str(Path(r"D:\简历信息\_search_page_probe.png")))
        print("[probe] 截图保存")

        # ---- E. 尝试各种方式切换岗位 ----
        out["switch_tests"] = []

        # 方式1: 直接设置 selectJob 然后触发搜索
        r1 = await page.evaluate("""() => {
            const tsc = document.querySelector('.talent-search-container');
            const vm = tsc.__vue__;
            const sub = vm.$data.subscribesList[0];
            if (!sub) return {ok: false, reason: 'no subscribes'};
            const oldJob = JSON.stringify(vm.$data.selectJob);
            vm.$data.selectJob = {
                jobid: sub.last_search_jobid || '',
                jobname: sub.last_search_job_name || sub.title || '',
                funtypeKeyword: sub.keyword || '',
            };
            // 触发事件
            const ev = new CustomEvent('position-changed', {bubbles: true});
            tsc.dispatchEvent(ev);
            return {
                ok: true,
                oldJob: oldJob,
                newJob: JSON.stringify(vm.$data.selectJob),
                target: sub.title,
            };
        }""")
        out["switch_tests"].append({"method": "set_selectJob_direct", "result": r1})

        # 方式2: 试试调用 updateSelectJobInfo
        r2 = await page.evaluate("""() => {
            const vm = document.querySelector('.talent-search-container').__vue__;
            if (typeof vm.updateSelectJobInfo !== 'function') {
                return {ok: false, reason: 'no updateSelectJobInfo'};
            }
            const sub = vm.$data.subscribesList[1];
            if (!sub) return {ok: false, reason: 'no second subscribe'};
            const oldJob = JSON.stringify(vm.$data.selectJob);
            vm.updateSelectJobInfo(sub);
            return {
                ok: true,
                oldJob: oldJob,
                newJob: JSON.stringify(vm.$data.selectJob),
                target: sub.title,
            };
        }""")
        out["switch_tests"].append({"method": "updateSelectJobInfo(item)", "result": r2})

        # 方式3: 试试 getSelectJob 然后触发
        r3 = await page.evaluate("""() => {
            const vm = document.querySelector('.talent-search-container').__vue__;
            if (typeof vm.getSelectJob !== 'function') {
                return {ok: false, reason: 'no getSelectJob'};
            }
            const oldJob = JSON.stringify(vm.$data.selectJob);
            vm.getSelectJob();
            return {
                ok: true,
                oldJob: oldJob,
                newJob: JSON.stringify(vm.$data.selectJob),
            };
        }""")
        out["switch_tests"].append({"method": "getSelectJob()", "result": r3})

        # 方式4: 试试 getSelectJobInfo
        r4 = await page.evaluate("""() => {
            const vm = document.querySelector('.talent-search-container').__vue__;
            if (typeof vm.getSelectJobInfo !== 'function') {
                return {ok: false, reason: 'no getSelectJobInfo'};
            }
            const oldJob = JSON.stringify(vm.$data.selectJob);
            vm.getSelectJobInfo();
            return {
                ok: true,
                oldJob: oldJob,
                newJob: JSON.stringify(vm.$data.selectJob),
            };
        }""")
        out["switch_tests"].append({"method": "getSelectJobInfo()", "result": r4})

        # 方式5: 点岗位标签后再点选项
        await page.evaluate("""() => {
            const tag = document.querySelector('.cur_selected_job_tag');
            if (tag) tag.click();
        }""")
        await asyncio.sleep(1)
        r5 = await page.evaluate("""() => {
            // 找弹出的岗位列表
            const items = document.querySelectorAll('.cur_selected_job_popover_item, .talent-subscribe-item, [class*="subscribe-item"], .el-select-dropdown__item');
            const out = {found: items.length, items: []};
            for (const item of items) {
                const style = getComputedStyle(item);
                const r = item.getBoundingClientRect();
                if (style.display !== 'none' && r.width > 0) {
                    out.items.push({
                        text: (item.innerText||'').trim().slice(0, 60),
                        cls: (item.className||'').slice(0, 100),
                        rect: {w: r.width, h: r.height},
                        html: item.outerHTML.slice(0, 500),
                    });
                }
            }
            return out;
        }""")
        out["switch_tests"].append({"method": "click_popup_items", "result": r5})

        # ---- 写文件 ----
        OUT.parent.mkdir(parents=True, exist_ok=True)
        with open(OUT, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=2)
        print(f"[probe] 全部数据已写入 {OUT}")

        await browser.close()
        return out


async def main():
    storage_path = "D:/resume-crawler/storage_state.json"
    async with async_playwright() as p:
        # 1. 登录（如果 storage_state 过期）
        # 先试试直接用
        test_b = await p.chromium.launch(headless=True)
        test_ctx = await test_b.new_context(storage_state=storage_path)
        test_page = await test_ctx.new_page()
        await test_page.goto("https://ehire.51job.com/Revision/talent/search", wait_until="domcontentloaded")
        await asyncio.sleep(3)
        expired = "/login" in test_page.url
        await test_b.close()

        if expired:
            print("[main] storage_state 过期，需要登录")
            ok = await login_once(p, storage_path)
            if not ok:
                print("[main] 登录失败")
                return
        else:
            print("[main] storage_state 有效")

        # 2. 探测
        result = await headless_probe(storage_path)
        if result:
            print("[main] ✅ 探测完成")

            # 打印关键结果
            print("\n========== 关键结果 ==========")
            for t in result.get("switch_tests", []):
                r = t["result"]
                if r.get("ok"):
                    print(f"  ✅ {t['method']}: {r.get('target','')} old={r.get('oldJob','')[:50]}... new={r.get('newJob','')[:50]}...")
                else:
                    print(f"  ❌ {t['method']}: {r.get('reason')}")

            popup = result.get("click_popup") or result.get("hover_popup") or []
            if popup:
                print(f"\n弹出层 ({len(popup)}):")
                for pp in popup:
                    print(f"  {pp['cls'][:80]} ({pp['rect']['w']}x{pp['rect']['h']})")
            else:
                print("\n⚠️ 没有找到弹出层")


if __name__ == "__main__":
    asyncio.run(main())