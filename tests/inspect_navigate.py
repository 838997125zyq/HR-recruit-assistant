"""inspect_navigate.py: 从 ehire 后台导航找新版搜索 URL"""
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

            # 1. 打开 ehire 后台（已登录态）
            print("=== 1. 打开 ehire 后台 ===")
            await page.goto("https://ehire.51job.com/Revision/navigate/", wait_until="domcontentloaded")
            await asyncio.sleep(4)
            print(f"  URL: {page.url}")
            print(f"  Title: {await page.title()}")

            # 2. 截全屏
            shot = Path(r"D:\简历信息\pipeline\ehire_backend.png")
            shot.parent.mkdir(parents=True, exist_ok=True)
            await page.screenshot(path=str(shot), full_page=True)
            print(f"  截图: {shot}")

            # 3. 列出所有可见菜单项（找含"搜索"/"简历"/"人才"/"候选"的菜单）
            print("\n=== 2. 找含'搜索'/'简历'/'人才'/'候选'的菜单项 ===")
            for kw in ["搜索简历", "搜索", "简历", "人才搜索", "找简历", "简历搜索", "候选人", "招聘", "觅才"]:
                # link
                cnt = await page.locator(f"a:has-text('{kw}')").count()
                # text
                cnt2 = await page.locator(f"text={kw}").count()
                if cnt > 0 or cnt2 > 0:
                    print(f"  ✅ '{kw}': a={cnt}, text={cnt2}")

            # 4. 列出所有 a 标签（找可能的菜单 URL）
            print("\n=== 3. 所有 a 标签 (href + text) ===")
            anchors = await page.evaluate("""
                () => {
                    const out = [];
                    document.querySelectorAll('a').forEach(a => {
                        const t = (a.textContent || '').trim().replace(/\\s+/g, ' ');
                        if (t && t.length < 30) {
                            out.push({href: a.href, text: t});
                        }
                    });
                    return out;
                }
            """)
            for a in anchors[:50]:
                if any(kw in a['text'] for kw in ['搜索', '简历', '人才', '候选', '觅才', '找', '招']):
                    print(f"  • {a['text']!r} → {a['href']}")

            # 5. body 文本关键块
            print("\n=== 4. body 文本关键块（搜索相关）===")
            body = await page.locator("body").text_content() or ""
            for line in body.split("\n"):
                line = line.strip()
                if any(kw in line for kw in ["搜索", "简历", "人才", "觅才", "找简历", "Candidate"]) and len(line) < 40 and line:
                    print(f"  • {line!r}")

        finally:
            await browser.close()


if __name__ == "__main__":
    asyncio.run(main())