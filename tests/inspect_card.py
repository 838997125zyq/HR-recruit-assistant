"""inspect_card.py: 在新版搜索页输入关键词看卡片 DOM"""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


async def main():
    from playwright.async_api import async_playwright

    storage = Path(r"D:\resume-crawler\storage_state.json")

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=False, slow_mo=300)
        try:
            context = await browser.new_context(
                storage_state=str(storage),
                viewport={"width": 1920, "height": 1080},
            )
            page = await context.new_page()

            # 1. 进新版搜索页
            print("=== 1. 进新版搜索页 ===")
            await page.goto("https://ehire.51job.com/Revision/talent/search", wait_until="domcontentloaded")
            await asyncio.sleep(4)
            print(f"  URL: {page.url}")

            # 2. 找搜索框 + 输入关键词
            print("\n=== 2. 找搜索框 ===")
            for sel in [
                "[placeholder*='搜索']",
                "[placeholder*='抖音']",
                "input.search-input",
                ".search-bar input",
                ".search-input input",
                "[class*='search'] input",
                "input[type='text']",
            ]:
                cnt = await page.locator(sel).count()
                if cnt > 0:
                    print(f"  ✅ {sel!r}: count={cnt}")
                    # dump placeholder
                    for i in range(cnt):
                        try:
                            ph = await page.locator(sel).nth(i).get_attribute("placeholder")
                            cls = await page.locator(sel).nth(i).get_attribute("class")
                            print(f"     [{i}] placeholder={ph!r} cls={cls!r}")
                        except Exception:
                            pass

            # 3. 填关键词 + 点搜索
            print("\n=== 3. 填 '抖音运营' 关键词 + 点搜索 ===")
            # 新版主搜索框 placeholder 是当前岗位名（不固定），用 evaluate 按位置找
            # 找顶部第一个非"姓名搜索"的 input
            kw_filled = await page.evaluate("""
                () => {
                    const inputs = Array.from(document.querySelectorAll('input.el-input__inner'));
                    for (const inp of inputs) {
                        const ph = inp.getAttribute('placeholder') || '';
                        // 排除"姓名搜索"、筛选框（"请输入"通常在筛选区）
                        if (!ph.includes('姓名') && !ph.includes('期望') &&
                            !ph.includes('性别') && !ph.includes('求职状态') &&
                            ph.length > 1) {
                            // 用 React 的方式设值（直接填 input.value 不一定触发 React state）
                            const nativeInputValueSetter = Object.getOwnPropertyDescriptor(
                                window.HTMLInputElement.prototype, 'value'
                            ).set;
                            nativeInputValueSetter.call(inp, '抖音运营');
                            inp.dispatchEvent(new Event('input', { bubbles: true }));
                            inp.dispatchEvent(new Event('change', { bubbles: true }));
                            return {ph, success: true};
                        }
                    }
                    return null;
                }
            """)
            print(f"  填值结果: {kw_filled}")
            await asyncio.sleep(1)
            # 点搜索按钮（蓝色）
            search_btn = page.locator("button:has-text('搜索')").first
            await search_btn.click()
            await asyncio.sleep(6)
            print(f"  搜索后 URL: {page.url}")

            # 4. dump 卡片
            print("\n=== 4. 卡片相关选择器统计 ===")
            for sel in [
                "[class*='item']",
                "[class*='card']",
                "[class*='talent']",
                "[class*='candidate']",
                "[class*='result']",
                "[class*='list']",
                "li",
                "tr",
            ]:
                cnt = await page.locator(sel).count()
                print(f"  {sel!r}: count={cnt}")

            # 5. dump 第一个卡片的外层 HTML（找类名）
            print("\n=== 5. dump 第一个 item 元素的 className（找真实卡片类） ===")
            items = await page.evaluate("""
                () => {
                    const all = document.querySelectorAll('[class*="item"]');
                    const cnt = {};
                    all.forEach(el => {
                        const cls = el.className || '';
                        // 取主要的 class 名
                        const main = cls.split(/\\s+/).filter(c => /item|card|talent|candidate|list/i.test(c))[0] || cls.split(/\\s+/)[0];
                        cnt[main] = (cnt[main] || 0) + 1;
                    });
                    return cnt;
                }
            """)
            print(f"  {items}")

            # 6. 找最像"人才卡片"的元素，看 outerHTML
            print("\n=== 6. dump 最像卡片的第一个元素 outerHTML ===")
            candidate_html = await page.evaluate("""
                () => {
                    const sels = ['[class*="talent-item"]', '[class*="resume-card"]', '[class*="candidate-item"]', '[class*="search-item"]', '[class*="item"][class*="card"]'];
                    for (const sel of sels) {
                        const el = document.querySelector(sel);
                        if (el) return {sel, html: el.outerHTML.slice(0, 2500)};
                    }
                    // 兜底：取第一个 [class*="item"] 但排除纯列表项
                    const all = document.querySelectorAll('[class*="item"]');
                    for (const el of all) {
                        if (el.children.length > 2 && (el.textContent || '').length > 50) {
                            return {sel: 'fallback', html: el.outerHTML.slice(0, 2500)};
                        }
                    }
                    return null;
                }
            """)
            if candidate_html:
                print(f"  selector: {candidate_html['sel']!r}")
                print(f"  HTML (前 2500 字):")
                print(f"  {candidate_html['html']}")
            else:
                print("  没找到卡片元素")

            # 7. 截图
            shot = Path(r"D:\简历信息\pipeline\talent_search_result.png")
            await page.screenshot(path=str(shot), full_page=True)
            print(f"\n=== 7. 截图: {shot} ===")

        finally:
            await browser.close()


if __name__ == "__main__":
    asyncio.run(main())