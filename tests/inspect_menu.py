"""inspect_menu.py: dump ehire 后台所有可见菜单的 href + text"""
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
            context = await browser.new_context(
                storage_state=str(storage),
                viewport={"width": 1920, "height": 1080},
            )
            page = await context.new_page()

            await page.goto("https://ehire.51job.com/Revision/navigate/", wait_until="domcontentloaded")
            await asyncio.sleep(4)

            # 1. 高清截图
            shot = Path(r"D:\简历信息\pipeline\ehire_backend_hd.png")
            shot.parent.mkdir(parents=True, exist_ok=True)
            await page.screenshot(path=str(shot), full_page=True)

            # 2. 详细 dump 所有菜单
            print("=== 所有可见菜单元素 (含 class 标识) ===")
            menus = await page.evaluate("""
                () => {
                    const out = [];
                    // 多种菜单容器选择器
                    const selectors = [
                        '.menu-item', '.nav-item', '[class*="menu"]',
                        '[class*="nav"]', '[class*="sidebar"] a',
                        'aside a', 'nav a', '.el-menu-item',
                    ];
                    const seen = new Set();
                    for (const sel of selectors) {
                        document.querySelectorAll(sel).forEach(el => {
                            const t = (el.textContent || '').trim().replace(/\\s+/g, ' ');
                            const href = el.href || el.getAttribute('href') || '';
                            if (t && t.length < 25 && t.length > 1 && !seen.has(t)) {
                                seen.add(t);
                                out.push({
                                    sel, tag: el.tagName,
                                    text: t,
                                    href: href,
                                    cls: el.className,
                                });
                            }
                        });
                    }
                    return out;
                }
            """)
            for m in menus:
                print(f"  • [{m['tag']}] {m['text']!r}  href={m['href']!r}  cls={m['cls'][:60]!r}")

            # 3. 找"人才搜索"对应的元素并点
            print("\n=== 点 '人才搜索' 看跳转 ===")
            talent_search = page.locator("text=人才搜索").first
            if await talent_search.count() > 0:
                print(f"  找到 '人才搜索' 元素，准备点击")
                try:
                    async with page.expect_navigation(timeout=10000):
                        await talent_search.click()
                    print(f"  跳转后 URL: {page.url}")
                    print(f"  Title: {await page.title()}")
                except Exception as e:
                    print(f"  点击/导航失败（可能 SPA 无完整 navigation）: {e}")
                    await asyncio.sleep(3)
                    print(f"  当前 URL: {page.url}")
                    print(f"  Title: {await page.title()}")

                await asyncio.sleep(2)
                shot2 = Path(r"D:\简历信息\pipeline\talent_search_page.png")
                await page.screenshot(path=str(shot2), full_page=True)
                print(f"  截图: {shot2}")

                # 关键 DOM
                print("\n  === 搜索页 DOM 关键元素 ===")
                for sel in [
                    "input[type='text']", "input[type='search']",
                    "[placeholder*='搜索']", "[placeholder*='关键词']",
                    "button:has-text('搜索')", "button:has-text('查询')",
                    ".search-input", ".talent-list", ".resume-card",
                    "[class*='item']", "[class*='card']", "[class*='result']",
                ]:
                    cnt = await page.locator(sel).count()
                    if cnt > 0:
                        print(f"    {sel!r}: count={cnt}")

                # body 关键文字
                body = (await page.locator("body").text_content() or "")[:800]
                print(f"\n  body 前 800 字: {body!r}")

        finally:
            await browser.close()


if __name__ == "__main__":
    asyncio.run(main())