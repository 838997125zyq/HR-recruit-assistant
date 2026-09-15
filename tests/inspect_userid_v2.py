"""inspect_userid_v2.py: 通过 hook XHR + 点击卡片找 userid"""
import asyncio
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

            # 拦截所有 XHR/fetch
            api_calls = []
            def on_request(req):
                rt = req.resource_type
                if rt in ('xhr', 'fetch'):
                    api_calls.append({
                        'method': req.method,
                        'url': req.url,
                        'post': req.post_data[:300] if req.post_data else None,
                    })
            page.on("request", on_request)

            await page.goto("https://ehire.51job.com/Revision/talent/search", wait_until="domcontentloaded")
            await asyncio.sleep(3)

            # 注入搜索词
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

            # 1. 抓所有卡片的 fingerprint：搜外层 outerHTML 中的 \d{6,} 数字
            print("=== 卡片 1 完整 outerHTML 中的所有大数字（6 位以上）===")
            card_html = await page.locator("div.item.resume-card").first.evaluate("el => el.outerHTML")
            print(f"  outerHTML 长度: {len(card_html)}")
            # 找所有 6+ 位数字
            big_numbers = set(re.findall(r'\b\d{6,}\b', card_html))
            print(f"  大数字: {big_numbers}")
            # 找所有 data-* 属性
            data_attrs = re.findall(r'(data-[a-z\-]+)="([^"]+)"', card_html)
            relevant = [(k, v) for k, v in data_attrs if 'user' in k.lower() or 'id' in k.lower() or 'talent' in k.lower() or 'cv' in k.lower()]
            print(f"  data-* 属性（带 user/id/talent/cv）: {relevant}")

            # 2. 用 Vue 组件向上找 parent，看是否有 currentResume / item
            print("\n=== 向上查找 Vue 父组件 ===")
            vue_parent_data = await page.evaluate("""
                () => {
                    const card = document.querySelector('div.item.resume-card');
                    if (!card) return {error: 'no card'};
                    let cur = card;
                    let depth = 0;
                    const out = [];
                    while (cur && depth < 10) {
                        const comp = cur.__vueParentComponent || cur.__vue__;
                        if (comp) {
                            const data = comp.proxy ? Object.keys(comp.proxy.$data || {}) : (comp._data ? Object.keys(comp._data) : []);
                            const props = comp.props ? Object.keys(comp.props) : [];
                            const setupState = comp.setupState ? Object.keys(comp.setupState) : [];
                            const info = {depth, tag: cur.tagName, cls: (cur.className || '').slice(0, 60), data, props, setupState};
                            // 看 props 里有没有 item / resume / candidate / data
                            if (comp.props) {
                                for (const k of ['item', 'resume', 'candidate', 'data', 'info', 'userInfo', 'resumeInfo']) {
                                    if (comp.props[k]) {
                                        info[`prop_${k}`] = JSON.stringify(comp.props[k]).slice(0, 800);
                                    }
                                }
                            }
                            // 看 setupState
                            if (comp.setupState) {
                                for (const k of Object.keys(comp.setupState)) {
                                    if (k.toLowerCase().includes('user') || k.toLowerCase().includes('id') || k.toLowerCase().includes('item')) {
                                        info[`setup_${k}`] = JSON.stringify(comp.setupState[k]).slice(0, 300);
                                    }
                                }
                            }
                            out.push(info);
                        }
                        cur = cur.parentElement;
                        depth++;
                    }
                    return out;
                }
            """)
            for layer in vue_parent_data:
                print(f"  深度 {layer.get('depth')}: <{layer.get('tag')}> cls='{layer.get('cls')}'")
                for k, v in layer.items():
                    if k.startswith('prop_') or k.startswith('setup_'):
                        print(f"    {k}: {v}")

            # 3. 点击"立即Hi聊"看触发啥 API
            print("\n=== 点击'立即Hi聊'看 XHR ===")
            api_calls.clear()
            try:
                await page.locator("div.item.resume-card").first.locator("button:has-text('立即Hi聊')").first.click()
                await asyncio.sleep(3)
            except Exception as e:
                print(f"  点击失败: {e}")
            for c in api_calls[:20]:
                print(f"  {c['method']} {c['url']}")
                if c['post']:
                    print(f"    POST: {c['post']}")

            # 4. 关弹窗，再点"电话沟通"
            print("\n=== 关弹窗后点 电话沟通 ===")
            await page.keyboard.press("Escape")
            await asyncio.sleep(1)
            api_calls.clear()
            try:
                await page.locator("div.item.resume-card").first.locator(".resume_download").first.click()
                await asyncio.sleep(3)
            except Exception as e:
                print(f"  点击失败: {e}")
            for c in api_calls[:20]:
                print(f"  {c['method']} {c['url']}")
                if c['post']:
                    print(f"    POST: {c['post']}")

        finally:
            await asyncio.sleep(2)
            await browser.close()


if __name__ == "__main__":
    asyncio.run(main())
