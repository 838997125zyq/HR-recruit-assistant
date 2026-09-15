"""inspect_card_full.py: dump 一张卡片的完整 outerHTML（找工作经历结构）"""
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
                            const setter = Object.getOwnPropertyDescriptor(
                                window.HTMLInputElement.prototype, 'value'
                            ).set;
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

            # dump 第一张卡片的完整 outerHTML
            html = await page.evaluate("""
                () => {
                    const card = document.querySelector('div.item.resume-card');
                    return card ? card.outerHTML : null;
                }
            """)
            if html:
                # 保存到文件便于分析
                out = Path(r"D:\简历信息\pipeline\card_full.html")
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_text(html, encoding='utf-8')
                print(f"HTML 已保存: {out}")
                print(f"长度: {len(html)} 字符")
                # 找带 work/edu/job/exp/school/class 类的元素
                import re
                print("\n=== 关键 class 元素统计 ===")
                for kw in ['work', 'edu', 'school', 'major', 'job', 'exp', 'experience', 'userexperience',
                           'resume-info', 'resume-detail', 'position-name', 'company-name']:
                    cnt = len(re.findall(rf'class="[^"]*{kw}[^"]*"', html, re.IGNORECASE))
                    if cnt > 0:
                        print(f"  .{kw}: {cnt} 处")

                print("\n=== ul/li 元素 ===")
                print(f"  <ul> 数: {len(re.findall(r'<ul', html))}")
                print(f"  <li> 数: {len(re.findall(r'<li', html))}")

                # 找包含工作经历关键词的 span
                print("\n=== 含'公司/职位/工作/岗位/经历'的 span/div 文本 ===")
                for m in re.finditer(r'<([a-z]+)[^>]*>([^<]{2,40})</\1>', html):
                    tag, text = m.group(1), m.group(2).strip()
                    if any(kw in text for kw in ['公司', '职位', '工作', '岗位', '经历', '大学', '学院']):
                        print(f"  <{tag}> {text!r}")
        finally:
            await browser.close()


if __name__ == "__main__":
    asyncio.run(main())