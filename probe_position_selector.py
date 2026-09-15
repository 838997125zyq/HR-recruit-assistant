"""Step 2 probe：探测搜索框左侧岗位选择器 + 下拉选项

探测内容：
1. 搜索框最左边的「岗位名称」元素
2. 点击后下拉菜单的 DOM 结构
3. Vue navList 里的所有岗位列表
4. Vue selectJob 当前岗位
5. 截图以便目视确认
"""
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from lib.config_loader import load_config
from lib.login import new_logged_in_context
from lib.logger import setup_logger

log = setup_logger()

PROBE_OUT = Path(r"D:\简历信息\_probe_position_selector.json")


async def main():
    cfg = load_config()
    browser, context, page, pw = await new_logged_in_context()

    try:
        await page.goto(
            "https://ehire.51job.com/Revision/talent/search",
            wait_until="domcontentloaded",
            timeout=30000,
        )
        await asyncio.sleep(4)

        if "/Revision/login" in page.url:
            raise RuntimeError("登录态过期")

        # ===== 1. Dump Vue navList / form / searchTexts =====
        vue_data = await page.evaluate("""
            () => {
                const tsc = document.querySelector('.talent-search-container');
                const vm = tsc && tsc.__vue__;
                if (!vm) return {error: 'no vm'};
                const d = vm.$data;

                // navList: 岗位导航列表（最关键！）
                let navList = [];
                if (d.navList) {
                    navList = JSON.parse(JSON.stringify(d.navList)).slice(0, 50);
                }

                // form 模型
                let form = {};
                if (d.form) {
                    form = JSON.parse(JSON.stringify(d.form));
                }

                // selectJob
                let selectJob = {};
                if (d.selectJob) {
                    selectJob = JSON.parse(JSON.stringify(d.selectJob));
                }

                // searchTexts
                let searchTexts = {};
                if (d.searchTexts) {
                    searchTexts = JSON.parse(JSON.stringify(d.searchTexts));
                }

                // curTab
                let curTab = d.curTab;

                return { navList, form, selectJob, searchTexts, curTab };
            }
        """)

        # ===== 3. 直接 dump 搜索框区域的完整 HTML =====
        search_html = await page.evaluate("""
            () => {
                // 找所有包含搜索类 input 的祖先容器
                const inputs = document.querySelectorAll('input.el-input__inner');
                for (const inp of inputs) {
                    const ph = inp.getAttribute('placeholder') || '';
                    if (ph.includes(' or ') || ph.length > 20) {
                        // 逐层向上找包含搜索按钮的容器
                        let el = inp.parentElement;
                        for (let level = 0; level < 8 && el; level++) {
                            if (el.querySelector('button') || el.className.includes('search')) {
                                return {
                                    container_level: level,
                                    container_cls: el.className.slice(0, 200),
                                    inner_html: el.outerHTML.slice(0, 12000),
                                };
                            }
                            el = el.parentElement;
                        }
                        // 兜底：返回 input 的祖父级
                        const grandpa = inp.closest('div[class]');
                        return {
                            container_level: -1,
                            container_cls: grandpa ? grandpa.className.slice(0, 200) : 'unknown',
                            inner_html: grandpa ? grandpa.outerHTML.slice(0, 12000) : inp.outerHTML,
                        };
                    }
                }
                return { error: 'no keyword input found' };
            }
        """)

        # ===== 4. 截图 =====
        screenshot_path = Path(r"D:\简历信息\_search_page.png")
        await page.screenshot(path=str(screenshot_path), full_page=False)
        log.info(f"📸 截图已保存: {screenshot_path}")

        # ===== 5. 写入输出 =====
        PROBE_OUT.parent.mkdir(parents=True, exist_ok=True)
        out = {
            "vue_data": vue_data,
            "search_html": search_html,
        }
        with open(PROBE_OUT, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=2)

        # 打印关键信息
        log.info(f"\n=== Vue navList ===")
        nav = vue_data.get("navList", [])
        log.info(f"navList 长度: {len(nav)}")
        for i, item in enumerate(nav):
            log.info(f"  [{i}] {json.dumps(item, ensure_ascii=False)[:200]}")

        log.info(f"\n=== selectJob ===")
        log.info(json.dumps(vue_data.get("selectJob", {}), ensure_ascii=False, indent=2))

        log.info(f"\n=== form ===")
        log.info(json.dumps(vue_data.get("form", {}), ensure_ascii=False, indent=2)[:500])

        log.info(f"\n=== 搜索框 HTML（前 2000 字符）===")
        html = search_html.get("inner_html", search_html.get("error", ""))
        log.info(html[:2000])

        log.warning("\n⚠️ 浏览器保持打开 120 秒，请手动检查截图 D:\\简历信息\\_search_page.png")
        log.warning("   重点关注搜索框最左边的岗位名称是哪个元素，点击后的下拉框什么样子")
        await asyncio.sleep(120)

    finally:
        await browser.close()
        await pw.stop()


if __name__ == "__main__":
    asyncio.run(main())