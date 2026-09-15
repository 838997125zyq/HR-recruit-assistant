"""Probe 3：dump 搜索页顶部区域所有可见可点击的元素，找岗位选择器"""
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from lib.config_loader import load_config
from lib.login import new_logged_in_context
from lib.logger import setup_logger

log = setup_logger()
PROBE_OUT = Path(r"D:\简历信息\_probe3_position.json")


async def main():
    cfg = load_config()
    browser, context, page, pw = await new_logged_in_context()

    try:
        await page.goto(
            "https://ehire.51job.com/Revision/talent/search",
            wait_until="domcontentloaded", timeout=30000)
        await asyncio.sleep(4)
        if "/Revision/login" in page.url:
            raise RuntimeError("登录态过期")

        # ========== 1. 找 <talent-search> 容器里所有可见元素 ==========
        dump = await page.evaluate("""
            () => {
                const out = { top_buttons: [], all_visible_spans: [], selectors_found: {} };

                // 试各种可能的选择器
                const candidates = new Map();

                // 找所有 visible 的 div/span/button，y < 350
                const all = document.querySelectorAll('div, span, button, a, i');
                for (const el of all) {
                    if (el.offsetParent === null) continue;
                    const r = el.getBoundingClientRect();
                    if (r.y < 0 || r.y > 350) continue;
                    if (r.width < 10 || r.height < 10) continue;
                    const text = (el.innerText || '').trim();
                    if (!text) continue;
                    const key = text + '|' + Math.round(r.x);
                    if (!candidates.has(key)) {
                        candidates.set(key, {
                            text: text.slice(0, 40),
                            tag: el.tagName.toLowerCase(),
                            cls: (el.className || '').slice(0, 80),
                            x: Math.round(r.x), y: Math.round(r.y),
                            w: Math.round(r.w), h: Math.round(r.h),
                            child_count: el.children.length,
                            // 检查是否可点击
                            onclick: typeof el.onclick === 'function' || el.getAttribute('onclick') !== null,
                            cursor: getComputedStyle(el).cursor,
                            role: el.getAttribute('role') || '',
                        });
                    }
                }

                // 转数组排序
                const arr = Array.from(candidates.values());
                arr.sort((a, b) => a.y - b.y || a.x - b.x);
                out.all_visible = arr;

                // ========== 2. 特定尝试：找 position / job / 岗 相关的元素 ==========
                const pos_keywords = ['position', 'job', '岗', '职'];

                // 找 class 含 position/job 的所有元素
                const pos_els = [];
                document.querySelectorAll('[class*="position"], [class*="job"], [class*="岗"], [class*="职"]');
                // 这个太宽泛了，换个方式
                for (const el of document.querySelectorAll('div, span')) {
                    const cls = el.className || '';
                    if (typeof cls !== 'string') continue;
                    const lower = cls.toLowerCase();
                    if (lower.includes('position') || lower.includes('job') || lower.includes('岗位')) {
                        if (el.offsetParent !== null) {
                            const r = el.getBoundingClientRect();
                            if (r.width > 0 && r.y < 400) {
                                pos_els.push({
                                    cls: cls.slice(0, 100),
                                    text: (el.innerText || '').trim().slice(0, 30),
                                    tag: el.tagName.toLowerCase(),
                                    rect: { x: Math.round(r.x), y: Math.round(r.y), w: Math.round(r.width), h: Math.round(r.height) },
                                });
                            }
                        }
                    }
                }
                out.position_class_elements = pos_els;

                // ========== 3. 尝试找 .talent-search-top 的子元素 ==========
                const top = document.querySelector('.talent-search-top');
                if (top) {
                    const topChildren = [];
                    for (const child of top.querySelectorAll('div, span, button')) {
                        const r = child.getBoundingClientRect();
                        if (r.width > 0 && r.height > 0) {
                            topChildren.push({
                                tag: child.tagName.toLowerCase(),
                                cls: (child.className || '').slice(0, 120),
                                text: (child.innerText || '').trim().slice(0, 50),
                                rect: { x: Math.round(r.x), y: Math.round(r.y), w: Math.round(r.w), h: Math.round(r.h) },
                                child_count: child.children.length,
                            });
                        }
                    }
                    out.talent_search_top = topChildren;
                    // 完整 HTML
                    out.talent_search_top_html = top.outerHTML.slice(0, 8000);
                }

                // ========== 4. 试 Vue 数据：有没有位置相关 ==========
                const tsc = document.querySelector('.talent-search-container');
                const vm = tsc && tsc.__vue__;
                if (vm && vm.$data) {
                    const d = vm.$data;
                    // 看看 searchParams / searchJavaParams
                    ['searchParams', 'searchJavaParams', 'searchFilter'].forEach(k => {
                        if (d[k]) {
                            out['vue_' + k] = JSON.stringify(d[k]).slice(0, 2000);
                        }
                    });
                }

                return out;
            }
        """)

        PROBE_OUT.parent.mkdir(parents=True, exist_ok=True)
        with open(PROBE_OUT, "w", encoding="utf-8") as f:
            json.dump(dump, f, ensure_ascii=False, indent=2)

        log.info(f"✅ 已 dump 到 {PROBE_OUT}")

        log.info("\n=== 顶部区域所有可见元素（按位置排序）===")
        for el in dump.get("all_visible", []):
            log.info(f"  y={el['y']:3d} x={el['x']:3d} [{el['tag']:4s}] {el['text'][:40]:30s} cls={el['cls'][:40]}")

        log.info("\n=== class 含 position/job/岗位 的可见元素 ===")
        for el in dump.get("position_class_elements", []):
            log.info(f"  {el}")

        log.info("\n=== talent-search-top 子元素 ===")
        for el in dump.get("talent_search_top", []):
            log.info(f"  y={el['rect']['y']:3d} [{el['tag']}] '{el['text']}' cls={el['cls']}")

        log.info("\n=== Vue searchParams ===")
        log.info(str(dump.get("vue_searchParams", "N/A"))[:500])

        log.warning("\n⚠️ 浏览器保持打开 120 秒，请从全部可见元素列表中辨认出岗位名称所在的元素")
        await asyncio.sleep(120)
    finally:
        await browser.close()
        await pw.stop()

if __name__ == "__main__":
    asyncio.run(main())