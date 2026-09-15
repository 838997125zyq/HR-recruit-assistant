"""diag_vue.py: 在搜索页诊断 Vue 组件中 itemsForShow 真实路径"""
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


async def main():
    from playwright.async_api import async_playwright

    storage = Path(r"D:\resume-crawler\storage_state.json")

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=False, slow_mo=100)
        try:
            context = await browser.new_context(storage_state=str(storage))
            page = await context.new_page()

            await page.goto("https://ehire.51job.com/Revision/talent/search", wait_until="domcontentloaded")
            await asyncio.sleep(3)
            await page.evaluate("""
                () => {
                    const inputs = Array.from(document.querySelectorAll('input.el-input__inner'));
                    for (const inp of inputs) {
                        const ph = inp.getAttribute('placeholder') || '';
                        if (!ph.includes('姓名') && !ph.includes('期望') &&
                            !ph.includes('性别') && !ph.includes('求职状态') &&
                            !ph.includes('请输入') && ph.length > 1) {
                            const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;
                            setter.call(inp, '抖音运营');
                            inp.dispatchEvent(new Event('input', { bubbles: true }));
                            return;
                        }
                    }
                }
            """)
            await asyncio.sleep(1)
            await page.locator("button:has-text('搜索')").first.click()
            await asyncio.sleep(5)

            result = await page.evaluate("""
                () => {
                    const stats = {
                        total_with_vue: 0,
                        with_setupState: 0,
                        with_data: 0,
                        with_proxy: 0,
                        keys_setupState: new Set(),
                        keys_data: new Set(),
                        keys_proxy: new Set(),
                        items_locations: [],
                    };
                    const allElems = document.querySelectorAll('*');
                    let idx = 0;
                    for (const el of allElems) {
                        const comp = el.__vueParentComponent;
                        if (!comp) continue;
                        stats.total_with_vue++;
                        if (comp.setupState && typeof comp.setupState === 'object') {
                            stats.with_setupState++;
                            try {
                                for (const k of Object.keys(comp.setupState)) {
                                    stats.keys_setupState.add(k);
                                    if (k.toLowerCase().includes('item') || k.toLowerCase().includes('show') || k.toLowerCase().includes('list')) {
                                        const v = comp.setupState[k];
                                        if (Array.isArray(v) && v.length > 0) {
                                            stats.items_locations.push({path: 'setupState.' + k, len: v.length, sample: JSON.stringify(v[0]).slice(0, 400)});
                                        }
                                    }
                                }
                            } catch(e) {}
                        }
                        if (comp._data && typeof comp._data === 'object') {
                            stats.with_data++;
                            try {
                                for (const k of Object.keys(comp._data)) {
                                    stats.keys_data.add(k);
                                    if (k.toLowerCase().includes('item') || k.toLowerCase().includes('show') || k.toLowerCase().includes('list')) {
                                        const v = comp._data[k];
                                        if (Array.isArray(v) && v.length > 0) {
                                            stats.items_locations.push({path: '_data.' + k, len: v.length, sample: JSON.stringify(v[0]).slice(0, 400)});
                                        }
                                    }
                                }
                            } catch(e) {}
                        }
                        if (comp.proxy) {
                            stats.with_proxy++;
                            try {
                                for (const k of Object.keys(comp.proxy)) {
                                    stats.keys_proxy.add(k);
                                    if (k === 'itemsForShow' || k.toLowerCase().includes('itemsforshow')) {
                                        const v = comp.proxy[k];
                                        if (Array.isArray(v) && v.length > 0) {
                                            stats.items_locations.push({path: 'proxy.' + k, len: v.length, sample: JSON.stringify(v[0]).slice(0, 400)});
                                        }
                                    }
                                }
                            } catch(e) {}
                        }
                        idx++;
                        if (idx > 5000) break;
                    }
                    stats.keys_setupState = Array.from(stats.keys_setupState).slice(0, 80);
                    stats.keys_data = Array.from(stats.keys_data).slice(0, 80);
                    stats.keys_proxy = Array.from(stats.keys_proxy).filter(k => !k.startsWith('$') && !k.startsWith('_')).slice(0, 80);
                    return stats;
                }
            """)
            print(json.dumps(result, ensure_ascii=False, indent=2))

        finally:
            await asyncio.sleep(2)
            await browser.close()


if __name__ == "__main__":
    asyncio.run(main())
