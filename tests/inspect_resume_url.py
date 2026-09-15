"""inspect_resume_url.py: 找 51job 真实 userid + 简历下载 URL"""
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

            # 拦截网络请求
            captured_requests = []
            def on_request(req):
                if 'ehire' in req.url or '51job' in req.url:
                    captured_requests.append({'method': req.method, 'url': req.url})
            page.on("request", on_request)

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

            # 1. 抓取第一张卡片的完整 _props + 找 userid
            print("=== 抓取卡片 Vue 组件的真实数据 ===")
            card_data = await page.evaluate("""
                () => {
                    const card = document.querySelector('div.item.resume-card');
                    if (!card) return {error: 'no card'};
                    // 找 Vue 组件
                    const vue = card.__vue__ || card.__vueParentComponent;
                    if (!vue) return {error: 'no vue'};

                    // 1. 看 _props
                    const props = vue.props || {};
                    const out = {
                        props_keys: Object.keys(props),
                    };
                    for (const k of Object.keys(props)) {
                        if (k.length < 50) {
                            const v = props[k];
                            if (v && typeof v === 'object') {
                                out[`prop_${k}`] = JSON.stringify(v).slice(0, 500);
                            } else {
                                out[`prop_${k}`] = v;
                            }
                        }
                    }
                    // 2. 看 _data
                    if (vue._data) {
                        out.data_keys = Object.keys(vue._data);
                        for (const k of Object.keys(vue._data)) {
                            const v = vue._data[k];
                            if (v && typeof v === 'object' && !Array.isArray(v)) {
                                out[`data_${k}`] = JSON.stringify(v).slice(0, 500);
                            } else {
                                out[`data_${k}`] = String(v).slice(0, 200);
                            }
                        }
                    }
                    // 3. 找父组件
                    const parent = vue.$parent;
                    if (parent) {
                        out.parent_data_keys = Object.keys(parent._data || {});
                    }
                    return out;
                }
            """)
            for k, v in card_data.items():
                print(f"  {k}: {v}")

            # 2. 找卡片内部所有可能的下载链接
            print("\n=== 找下载按钮/链接 ===")
            downloads = await page.evaluate("""
                () => {
                    const card = document.querySelector('div.item.resume-card');
                    const out = [];
                    card.querySelectorAll('button, a, [class*="download"], [class*="view"], [class*="detail"]').forEach(el => {
                        const t = (el.textContent || '').trim().replace(/\\s+/g, ' ');
                        const cls = el.className || '';
                        if (t.length < 30 && (t || cls)) {
                            out.push({tag: el.tagName, text: t.slice(0, 30), cls: cls.slice(0, 80)});
                        }
                    });
                    return out;
                }
            """)
            for d in downloads:
                print(f"  {d}")

            # 3. hover 卡片看是否出现"查看简历"按钮
            print("\n=== hover 卡片 ===")
            first_card = page.locator("div.item.resume-card").first
            await first_card.hover()
            await asyncio.sleep(1)
            hover_html = await first_card.evaluate("el => el.outerHTML.slice(-2500)")
            print(f"  hover 后 outerHTML 后 2500 字符:")
            print(f"  {hover_html}")

            # 4. 找"查看简历"或"下载简历"按钮
            print("\n=== 找 查看/下载 按钮 ===")
            for kw in ['查看', '下载', '查看简历', '下载简历', '简历详情', '详情', 'View', 'Download']:
                cnt = await page.locator(f"text={kw}").count()
                if cnt > 0:
                    print(f"  文本 '{kw}': {cnt} 个")
                    # 拿第一个
                    for i in range(cnt):
                        try:
                            elem = page.locator(f"text={kw}").nth(i)
                            tag = await elem.evaluate("e => e.tagName")
                            cls = await elem.evaluate("e => e.className")
                            visible = await elem.is_visible()
                            cls_short = cls[:50] if cls else ''
                            print(f"    [{i}] <{tag}> cls='{cls_short}' visible={visible}")
                        except Exception:
                            pass

            # 5. 关闭浏览器前 dump 网络请求
            print(f"\n=== 抓取期间 ehire/51job 请求数: {len(captured_requests)} ===")
            for req in captured_requests[:20]:
                print(f"  {req['method']} {req['url']}")

        finally:
            await browser.close()


if __name__ == "__main__":
    asyncio.run(main())
