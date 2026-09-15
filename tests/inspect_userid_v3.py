"""inspect_userid_v3.py: 找 Vue 组件 setupState 里的 userid"""
import asyncio
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


async def main():
    from playwright.async_api import async_playwright

    storage = Path(r"D:\resume-crawler\storage_state.json")

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=False, slow_mo=200)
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

            # 深度遍历 Vue 父组件，dump 所有 props 和 setupState
            print("=== 全部父组件 setup/data/props 包含 userId/resumeId 关键字 ===")
            full_dump = await page.evaluate("""
                () => {
                    const card = document.querySelector('div.item.resume-card');
                    if (!card) return {error: 'no card'};
                    let cur = card;
                    let depth = 0;
                    const out = [];
                    while (cur && depth < 15) {
                        const comp = cur.__vueParentComponent || cur.__vue__;
                        if (comp) {
                            const info = {depth, tag: cur.tagName, cls: (cur.className || '').slice(0, 60)};
                            // setupState
                            if (comp.setupState) {
                                for (const k of Object.keys(comp.setupState)) {
                                    try {
                                        const v = comp.setupState[k];
                                        if (v == null) continue;
                                        const s = (typeof v === 'object') ? JSON.stringify(v).slice(0, 1500) : String(v).slice(0, 200);
                                        // 含 userId/resumeId/accountId 关键字
                                        if (/user.{0,3}id|resume.?id|account.?id|userid|resumeid/i.test(k) ||
                                            /\\b\\d{8,11}\\b/.test(s)) {
                                            info[`setupState.${k}`] = s;
                                        }
                                    } catch (e) {}
                                }
                            }
                            // data
                            if (comp._data) {
                                for (const k of Object.keys(comp._data)) {
                                    try {
                                        const v = comp._data[k];
                                        if (v == null) continue;
                                        const s = (typeof v === 'object') ? JSON.stringify(v).slice(0, 1500) : String(v).slice(0, 200);
                                        if (/user.{0,3}id|resume.?id|account.?id|userid|resumeid|item|info|resume/i.test(k) ||
                                            /\\b\\d{8,11}\\b/.test(s)) {
                                            info[`data.${k}`] = s;
                                        }
                                    } catch (e) {}
                                }
                            }
                            // props
                            if (comp.props) {
                                for (const k of Object.keys(comp.props)) {
                                    try {
                                        const v = comp.props[k];
                                        if (v == null) continue;
                                        const s = (typeof v === 'object') ? JSON.stringify(v).slice(0, 1500) : String(v).slice(0, 200);
                                        if (/user.{0,3}id|resume.?id|account.?id|userid|resumeid|item|info|resume|index/i.test(k) ||
                                            /\\b\\d{8,11}\\b/.test(s)) {
                                            info[`props.${k}`] = s;
                                        }
                                    } catch (e) {}
                                }
                            }
                            if (Object.keys(info).length > 3) out.push(info);
                        }
                        cur = cur.parentElement;
                        depth++;
                    }
                    return out;
                }
            """)
            for layer in full_dump:
                print(f"\n  深度 {layer.get('depth')}: <{layer.get('tag')}> cls='{layer.get('cls')}'")
                for k, v in layer.items():
                    if k in ('depth', 'tag', 'cls'):
                        continue
                    print(f"    {k} = {v}")

        finally:
            await asyncio.sleep(2)
            await browser.close()


if __name__ == "__main__":
    asyncio.run(main())
