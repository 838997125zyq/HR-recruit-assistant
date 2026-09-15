"""inspect_pdf_url.py: 找简历预览/PDF URL"""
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

            api_calls = []
            new_pages = []

            def on_request(req):
                if req.resource_type in ('xhr', 'fetch', 'document'):
                    api_calls.append({
                        'method': req.method,
                        'url': req.url,
                        'post': req.post_data[:300] if req.post_data else None,
                    })
            page.on("request", on_request)

            async def on_new_page(new_page):
                new_pages.append(new_page.url)
                new_page.on("request", on_request)
            context.on("page", lambda p: asyncio.create_task(on_new_page(p)))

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

            # 抓第一张卡片的 userid（从 outerHTML 提）
            print("=== 抓第一张卡片的所有大数字 ===")
            card_html = await page.locator("div.item.resume-card").first.evaluate("el => el.outerHTML")
            big_numbers = list(set(re.findall(r'\b\d{6,}\b', card_html)))
            print(f"  数字: {big_numbers}")
            # 9 位的可能是 userid
            user_id_candidates = [n for n in big_numbers if len(n) == 9]
            print(f"  9位候选: {user_id_candidates}")

            # 尝试点击姓名（看是否打开新页面）
            print("\n=== 点击姓名链接 ===")
            api_calls.clear()
            try:
                name_el = page.locator("div.item.resume-card .firstline .name, div.item.resume-card span.name, div.item.resume-card .user .name").first
                cnt = await name_el.count()
                print(f"  姓名元素数: {cnt}")
                if cnt:
                    async with context.expect_page(timeout=5000) as new_page_info:
                        await name_el.click()
                    new_page = await new_page_info.value
                    await new_page.wait_for_load_state("domcontentloaded", timeout=10000)
                    print(f"  新页面 URL: {new_page.url}")
                    await asyncio.sleep(3)
                    print(f"\n  新页面后 5s 内的 XHR/document 请求:")
                    for c in api_calls[:30]:
                        if 'static' not in c['url'] and 'cdn' not in c['url']:
                            print(f"  {c['method']} {c['url']}")
                            if c['post']:
                                print(f"    POST: {c['post']}")
            except Exception as e:
                print(f"  无新页面: {e}")
                # 看看当前页 URL
                print(f"  当前页 URL: {page.url}")

            # 找简历预览 button
            print("\n=== 在新打开页面找 PDF/预览/下载按钮 ===")
            pages = context.pages
            print(f"  当前 pages 数: {len(pages)}")
            for i, pg in enumerate(pages):
                print(f"  Page[{i}] URL: {pg.url}")

            # 新页面截屏 + 抓 outerHTML
            if len(pages) > 1:
                detail_page = pages[-1]
                # 看 URL 里有 userid 没
                m = re.search(r'(\d{8,12})', detail_page.url)
                if m:
                    print(f"  URL 中的数字: {m.group(1)}")
                # 看页面顶部 H1 或 title
                title = await detail_page.title()
                print(f"  detail title: {title}")
                # 找 .pdf 元素或按钮
                btns = await detail_page.evaluate("""
                    () => {
                        const out = [];
                        document.querySelectorAll('a, button').forEach(el => {
                            const t = (el.textContent || '').trim().slice(0, 20);
                            const href = el.href || el.getAttribute('href') || '';
                            const cls = el.className || '';
                            if (t && t.length < 15 && (href || cls.includes('print') || cls.includes('pdf') || cls.includes('download'))) {
                                out.push({tag: el.tagName, text: t, href: href.slice(0, 200), cls: cls.slice(0, 80)});
                            }
                        });
                        // 全局 window 中的 userid
                        const w = {};
                        for (const k of ['userid', 'userId', 'currentUserId', 'resumeId', 'cvId']) {
                            if (window[k]) w[k] = window[k];
                        }
                        return {buttons: out, globals: w};
                    }
                """)
                print(f"  全局变量: {btns.get('globals')}")
                for b in btns.get('buttons', [])[:15]:
                    print(f"    {b}")

        finally:
            await asyncio.sleep(3)
            await browser.close()


if __name__ == "__main__":
    asyncio.run(main())
