"""diag_vue3.py: Vue 2 - 通过 __vue__ 找 itemsForShow"""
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
            await asyncio.sleep(6)

            result = await page.evaluate("""
                () => {
                    const out = {};

                    // tsc 上的 __vue__
                    const tsc = document.querySelector('.talent-search-container');
                    if (tsc && tsc.__vue__) {
                        const vm = tsc.__vue__;
                        out.tsc_keys = Object.keys(vm).filter(k => !k.startsWith('$') && !k.startsWith('_')).slice(0, 80);
                        out.tsc_has_data = !!vm.$data;
                        if (vm.$data) {
                            out.tsc_data_keys = Object.keys(vm.$data).slice(0, 80);
                            // 查 itemsForShow / list-like keys
                            for (const k of Object.keys(vm.$data)) {
                                const v = vm.$data[k];
                                if (Array.isArray(v) && v.length > 0 && typeof v[0] === 'object') {
                                    if (v[0].userid !== undefined || v[0].base_info !== undefined ||
                                        k.toLowerCase().includes('item') || k.toLowerCase().includes('show') ||
                                        k.toLowerCase().includes('list') || k.toLowerCase().includes('result')) {
                                        out['arr_' + k] = {len: v.length, sample: JSON.stringify(v[0]).slice(0, 500)};
                                    }
                                }
                            }
                        }
                        // 向上找根
                        let p = vm.$parent;
                        let depth = 0;
                        while (p && depth < 10) {
                            if (p.$data) {
                                for (const k of Object.keys(p.$data)) {
                                    const v = p.$data[k];
                                    if (Array.isArray(v) && v.length > 0 && typeof v[0] === 'object' &&
                                        (v[0].userid !== undefined || v[0].base_info !== undefined)) {
                                        out['parent' + depth + '_' + k] = {len: v.length, sample: JSON.stringify(v[0]).slice(0, 500)};
                                    }
                                }
                            }
                            p = p.$parent;
                            depth++;
                        }
                        // 也下钻到子组件
                        function walk(vm, depth, prefix) {
                            if (depth > 8) return;
                            if (vm.$data) {
                                for (const k of Object.keys(vm.$data)) {
                                    const v = vm.$data[k];
                                    if (Array.isArray(v) && v.length > 0 && typeof v[0] === 'object' &&
                                        (v[0].userid !== undefined || v[0].base_info !== undefined)) {
                                        out[prefix + '_' + k] = {len: v.length, sample: JSON.stringify(v[0]).slice(0, 500)};
                                    }
                                }
                            }
                            if (vm.$children) {
                                for (let i = 0; i < vm.$children.length && i < 20; i++) {
                                    walk(vm.$children[i], depth + 1, prefix + '.c' + i);
                                }
                            }
                        }
                        walk(vm, 0, 'tsc');
                    }
                    return out;
                }
            """)
            print(json.dumps(result, ensure_ascii=False, indent=2))

        finally:
            await asyncio.sleep(2)
            await browser.close()


if __name__ == "__main__":
    asyncio.run(main())
