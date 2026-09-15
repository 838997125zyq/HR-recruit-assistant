"""inspect_userid.py: 点一张卡片看 detail URL 包含啥 userid"""
import asyncio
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

            # 找第一张卡片
            print("=== 找第一张卡片 ===")
            card_count = await page.locator("div.item.resume-card").count()
            print(f"  卡片数: {card_count}")

            if card_count > 0:
                # 取卡片的 Vue component 内部数据
                first_card = page.locator("div.item.resume-card").first
                # 1. 看 outerHTML 看是否有隐藏的 userid 属性
                html = await first_card.evaluate("el => el.outerHTML")
                print(f"\n  卡片 outerHTML 前 800 字符:")
                print(f"  {html[:800]}")

                # 2. 找内部 Vue 组件的 __vueParentComponent / __vue__
                vue_data = await first_card.evaluate("""
                    (el) => {
                        const out = {};
                        // Vue 3
                        if (el.__vueParentComponent) {
                            out.parent = Object.keys(el.__vueParentComponent);
                        }
                        if (el.__vue__) {
                            out.vue3 = Object.keys(el.__vue__);
                        }
                        if (el._vnode) {
                            out._vnode = Object.keys(el._vnode);
                        }
                        // 找最近的 __vueParentComponent
                        let cur = el;
                        while (cur && !cur.__vueParentComponent) cur = cur.parentElement;
                        if (cur) {
                            const comp = cur.__vueParentComponent;
                            out.component_keys = comp ? Object.keys(comp) : null;
                            if (comp && comp.props) {
                                out.props_keys = Object.keys(comp.props);
                                // 看 props.userid / candidate / data
                                for (const k of Object.keys(comp.props)) {
                                    if (k.includes('user') || k.includes('id') || k.includes('talent') || k.includes('candidate')) {
                                        out[`prop_${k}`] = JSON.stringify(comp.props[k]).slice(0, 300);
                                    }
                                }
                            }
                            if (comp && comp.ctx) {
                                out.ctx_keys = Object.keys(comp.ctx);
                            }
                        }
                        return out;
                    }
                """)
                print(f"\n  Vue 组件信息:")
                for k, v in vue_data.items():
                    print(f"    {k}: {v}")

                # 3. 点卡片看 URL
                print("\n=== 点第一张卡片（不导航，只看 URL 变化）===")
                # 监听路由变化
                await page.evaluate("() => { window.__beforeClick = window.location.href; }")
                try:
                    async with page.expect_navigation(timeout=8000, wait_until="domcontentloaded"):
                        await first_card.click()
                except Exception as nav_err:
                    print(f"  expect_navigation 失败（可能 SPA 不触发 navigation）: {nav_err}")
                    await first_card.click()  # 再点一次
                    await asyncio.sleep(3)
                print(f"  当前 URL: {page.url}")

                # 4. 看 detail 页 DOM（找 userid 字段或带 userid 的元素）
                print("\n=== Detail 页面 userid 线索 ===")
                url_parts = page.url.split("/")
                for part in url_parts:
                    if any(kw in part.lower() for kw in ['user', 'id', 'talent', 'candidate', 'detail']):
                        print(f"  URL 包含 user/candidate 关键词: {part}")

                # DOM 查找
                elements_with_userid = await page.evaluate("""
                    () => {
                        const out = [];
                        document.querySelectorAll('[data-userid], [data-user-id], [data-candidate-id], [data-talent-id]').forEach(el => {
                            out.push({tag: el.tagName, attrs: Object.fromEntries([...el.attributes].map(a => [a.name, a.value])), text: (el.textContent || '').slice(0, 100)});
                        });
                        // 找含 userid/candidateId/uid 的全局变量
                        for (const k of Object.keys(window)) {
                            if (typeof window[k] === 'string' && /\\d{6,}/.test(window[k]) && k.length < 20) {
                                out.push({global: k, value: window[k]});
                            }
                        }
                        return out;
                    }
                """)
                for e in elements_with_userid:
                    print(f"  {e}")

        finally:
            await browser.close()


if __name__ == "__main__":
    asyncio.run(main())
