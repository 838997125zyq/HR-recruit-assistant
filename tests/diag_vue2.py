"""diag_vue2.py: 直接检查 talent-search-container 和卡片本身的 Vue 句柄"""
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
                    out.cards_count = document.querySelectorAll('div.item.resume-card').length;
                    out.tsc_count = document.querySelectorAll('.talent-search-container').length;

                    // 检查 body 是否有 Vue 句柄
                    const body = document.body;
                    out.body_has_vueParent = !!body.__vueParentComponent;
                    out.body_has_vue = !!body.__vue__;
                    out.body_props = Object.getOwnPropertyNames(body).filter(k => k.startsWith('__')).slice(0, 20);

                    // 直接探查 .talent-search-container
                    const tsc = document.querySelector('.talent-search-container');
                    if (tsc) {
                        out.tsc_props = Object.getOwnPropertyNames(tsc).filter(k => k.startsWith('__')).slice(0, 20);
                        out.tsc_has_vueParent = !!tsc.__vueParentComponent;
                        if (tsc.__vueParentComponent) {
                            const comp = tsc.__vueParentComponent;
                            out.comp_keys = Object.keys(comp).filter(k => !k.startsWith('$')).slice(0, 30);
                            out.comp_has_data = !!comp._data;
                            out.comp_has_setupState = !!comp.setupState;
                            out.comp_has_proxy = !!comp.proxy;
                            if (comp._data) {
                                out.data_keys = Object.keys(comp._data).slice(0, 50);
                                if (Array.isArray(comp._data.itemsForShow)) {
                                    out.itemsForShow_len = comp._data.itemsForShow.length;
                                    out.itemsForShow_sample = JSON.stringify(comp._data.itemsForShow[0]).slice(0, 800);
                                }
                            }
                            if (comp.setupState) {
                                out.setupState_keys = Object.keys(comp.setupState).slice(0, 50);
                            }
                            if (comp.proxy) {
                                out.proxy_keys = Object.keys(comp.proxy).filter(k => !k.startsWith('$') && !k.startsWith('_')).slice(0, 50);
                            }
                            if (comp.ctx) {
                                out.ctx_keys = Object.keys(comp.ctx).filter(k => !k.startsWith('$') && !k.startsWith('_')).slice(0, 50);
                            }
                        }
                    }

                    // 检查第一张卡片
                    const card = document.querySelector('div.item.resume-card');
                    if (card) {
                        out.card_props = Object.getOwnPropertyNames(card).filter(k => k.startsWith('__')).slice(0, 20);
                    }

                    // 找 #app
                    const app = document.querySelector('#app');
                    if (app) {
                        out.app_props = Object.getOwnPropertyNames(app).filter(k => k.startsWith('__')).slice(0, 20);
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
