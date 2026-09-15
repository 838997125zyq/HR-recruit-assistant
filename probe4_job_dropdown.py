"""Probe 4：点击岗位标签，dump 下拉菜单选项"""
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from lib.config_loader import load_config
from lib.login import new_logged_in_context
from lib.logger import setup_logger

log = setup_logger()
PROBE_OUT = Path(r"D:\简历信息\_probe4_job_dropdown.json")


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

        # 1. dump 点击前 DOM
        before_html = await page.evaluate("""
            () => {
                const tag = document.querySelector('span.cur_selected_job_tag');
                if (!tag) return 'not found';
                return {
                    outer: tag.outerHTML.slice(0, 1000),
                    parent_html: tag.closest('.talent_search_head') ?
                        tag.closest('.talent_search_head').outerHTML.slice(0, 5000) : 'no parent',
                };
            }
        """)
        log.info(f"点击前: {json.dumps(before_html, ensure_ascii=False)[:500]}")

        # 2. 点击岗位标签
        clicked = await page.evaluate("""
            () => {
                const tag = document.querySelector('span.cur_selected_job_tag');
                if (!tag) return false;
                tag.dispatchEvent(new MouseEvent('click', { bubbles: true }));
                return true;
            }
        """)
        log.info(f"点击结果: {clicked}")
        await asyncio.sleep(3)

        # 3. dump 点击后整个 body DOM 变化（找新出现的 dropdown/popper）
        after = await page.evaluate("""
            () => {
                const out = {};

                // 所有 el-select-dropdown
                const drops = document.querySelectorAll('.el-select-dropdown, .el-popper, [class*="popper"], [class*="dropdown"], [class*="popover"]');
                out.dropdowns = [];
                for (const d of drops) {
                    const r = d.getBoundingClientRect();
                    if (r.width > 0 || r.height > 0 || d.style.display !== 'none') {
                        out.dropdowns.push({
                            cls: (d.className || '').slice(0, 120),
                            id: d.id || '',
                            display: getComputedStyle(d).display,
                            rect: { w: Math.round(r.w), h: Math.round(r.h) },
                            html: d.outerHTML.slice(0, 3000),
                        });
                    }
                }

                // 所有 role=listbox / role=option
                const listboxes = document.querySelectorAll('[role="listbox"], [role="option"]');
                out.listboxes = [];
                for (const l of listboxes) {
                    out.listboxes.push({
                        role: l.getAttribute('role'),
                        text: (l.innerText || '').trim().slice(0, 200),
                        html: l.outerHTML.slice(0, 1000),
                    });
                }

                // 找所有包含岗位名称的新可见元素
                const new_visible = [];
                const all = document.querySelectorAll('div, span, li');
                for (const el of all) {
                    if (el.offsetParent === null) continue;
                    const r = el.getBoundingClientRect();
                    if (r.y < 180 || r.y > 600) continue;  // tag 在 y=186，下拉应该在下方
                    if (r.width < 50 || r.height < 20) continue;
                    const text = (el.innerText || '').trim();
                    if (!text || text.length > 30) continue;
                    // 只看 y > 220（tag 下方）的元素
                    if (r.y < 220) continue;
                    if (new_visible.some(e => e.text === text)) continue;
                    new_visible.push({
                        text,
                        y: Math.round(r.y),
                        x: Math.round(r.x),
                        tag: el.tagName.toLowerCase(),
                        cls: (el.className || '').slice(0, 60),
                    });
                }
                out.new_visible_below_tag = new_visible;

                // 强制找：el-tag 后面出现的下拉
                const tag = document.querySelector('span.cur_selected_job_tag');
                if (tag) {
                    const parent = tag.closest('.talent_search_head');
                    if (parent) {
                        const next = parent.nextElementSibling || parent.parentElement.nextElementSibling;
                        if (next) {
                            out.next_sibling = {
                                cls: (next.className || '').slice(0, 100),
                                html: next.outerHTML.slice(0, 2000),
                            };
                        }
                    }
                    // 可能下拉是 body 的直属子元素
                    const tagRect = tag.getBoundingClientRect();
                    out.tag_rect = { x: tagRect.x, y: tagRect.y, w: tagRect.width, h: tagRect.height };
                }

                // 找新出现的 .el-select-dropdown__list / .el-select-dropdown__item
                const items = document.querySelectorAll('.el-select-dropdown__item, [class*="job-tag"], [class*="job_item"]');
                out.job_items = [];
                for (const it of items) {
                    out.job_items.push({
                        text: (it.innerText || '').trim().slice(0, 50),
                        cls: (it.className || '').slice(0, 80),
                        html: it.outerHTML.slice(0, 500),
                    });
                }

                return out;
            }
        """)

        PROBE_OUT.parent.mkdir(parents=True, exist_ok=True)
        with open(PROBE_OUT, "w", encoding="utf-8") as f:
            json.dump(after, f, ensure_ascii=False, indent=2)

        log.info(f"\n=== 下拉菜单项 ===")
        for item in after.get("job_items", []):
            log.info(f"  {item['text']:30s} cls={item['cls']}")
        log.info(f"\n=== 新可见元素（tag 下方 y>220）===")
        for el in after.get("new_visible_below_tag", []):
            log.info(f"  y={el['y']} '{el['text']}' [{el['tag']}] cls={el['cls']}")
        log.info(f"\n=== dropdowns 组件 ===")
        for d in after.get("dropdowns", []):
            log.info(f"  cls={d['cls'][:60]} rect={d['rect']}")
        log.info(f"\n=== listboxes ===")
        for l in after.get("listboxes", []):
            log.info(f"  role={l['role']} text='{l['text']}'")
        if after.get("next_sibling"):
            log.info(f"\n=== next_sibling ===")
            log.info(after["next_sibling"]["html"][:500])

        log.warning("\n⚠️ 浏览器保持打开 120 秒，请观察点击岗位标签后是否出现了下拉菜单，以及菜单的内容")
        await asyncio.sleep(120)
    finally:
        await browser.close()
        await pw.stop()


if __name__ == "__main__":
    asyncio.run(main())