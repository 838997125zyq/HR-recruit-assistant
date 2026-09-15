"""diag_vue4.py: 显示 itemsForShow[0] 完整 keys 与 selectJob 全貌"""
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
                    const tsc = document.querySelector('.talent-search-container');
                    const vm = tsc && tsc.__vue__;
                    if (!vm) return {error: 'no vm'};
                    const items = vm.$data.itemsForShow || [];
                    const cards = document.querySelectorAll('div.item.resume-card');
                    const out = {
                        items_len: items.length,
                        cards_len: cards.length,
                        first_keys: items.length ? Object.keys(items[0]) : [],
                        first_full: items.length ? JSON.stringify(items[0]) : null,
                        selectJob: JSON.stringify(vm.$data.selectJob).slice(0, 800),
                        // 名字探测：从 cards 拉前 5 个，从 itemsForShow 拉前 5 个对应字段
                        sample_cards: [],
                        sample_items: [],
                    };
                    for (let i = 0; i < Math.min(5, cards.length); i++) {
                        const nm = cards[i].querySelector('.firstline .name, span.name');
                        out.sample_cards.push({i, name: nm ? nm.textContent.trim() : null});
                    }
                    for (let i = 0; i < Math.min(5, items.length); i++) {
                        const it = items[i];
                        out.sample_items.push({
                            i,
                            userid: it.userid,
                            base_info_resume_name: it.base_info && it.base_info.resume_name,
                            recent_company: it.recent_work_info && it.recent_work_info.recent_company,
                            keys_count: Object.keys(it).length,
                        });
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
