"""Probe 5：多种方式试岗位切换 + Vue 数据探索"""
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from lib.config_loader import load_config
from lib.login import new_logged_in_context
from lib.logger import setup_logger

log = setup_logger()
PROBE_OUT = Path(r"D:\简历信息\_probe5_job_switch.json")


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

        # ===== 1. Vue 数据深度探测 =====
        vue_deep = await page.evaluate("""
            () => {
                const tsc = document.querySelector('.talent-search-container');
                const vm = tsc && tsc.__vue__;
                if (!vm || !vm.$data) return {};

                const d = vm.$data;
                const out = {};

                // 所有与 position/job/岗位 相关的 data 属性
                const relevant = Object.keys(d).filter(k =>
                    /job|position|post|select|cur|岗|职/.test(k)
                );
                out.relevant_keys = relevant;

                const sampled = {};
                for (const k of relevant) {
                    const v = d[k];
                    if (Array.isArray(v)) {
                        sampled[k] = JSON.stringify(v.slice(0, 3)).slice(0, 500);
                    } else if (typeof v === 'object' && v !== null) {
                        sampled[k] = JSON.stringify(v).slice(0, 500);
                    } else {
                        sampled[k] = String(v).slice(0, 200);
                    }
                }
                out.sampled = sampled;

                // 特别注意：找所有可能包含职位列表的数组
                const arrays = {};
                for (const k of Object.keys(d)) {
                    if (Array.isArray(d[k]) && d[k].length > 0) {
                        // 检查数组元素是否有 jobname / jobid / position 等字段
                        const first = d[k][0];
                        if (first && typeof first === 'object') {
                            const keys = Object.keys(first);
                            if (keys.some(k => /job|position|post|岗|职|name/.test(k))) {
                                arrays[k] = {
                                    len: d[k].length,
                                    sample_keys: keys.slice(0, 20),
                                    first: JSON.stringify(first).slice(0, 300),
                                };
                            }
                        }
                    }
                }
                out.position_arrays = arrays;

                return out;
            }
        """)

        log.info("=== Vue 岗位相关数据 ===")
        log.info(f"相关 keys: {vue_deep.get('relevant_keys', [])}")
        for k, v in vue_deep.get('sampled', {}).items():
            log.info(f"  {k}: {v[:200]}")
        log.info("\n=== 可能含职位列表的数组 ===")
        for k, v in vue_deep.get('position_arrays', {}).items():
            log.info(f"  {k}: len={v['len']} sample={v['first'][:200]}")

        # ===== 2. 试 hover tag（不是 click）=====
        await page.evaluate("""
            () => {
                const tag = document.querySelector('span.cur_selected_job_tag');
                if (tag) tag.dispatchEvent(new MouseEvent('mouseenter', { bubbles: true }));
            }
        """)
        await asyncio.sleep(2)

        hover_result = await page.evaluate("""
            () => {
                const out = {};

                // 找新出现的 visible 弹层
                // 找所有 el-popover / el-tooltip__popper
                const poppers = document.querySelectorAll('.el-popover, .el-tooltip__popper, [class*="popper"]');
                out.poppers = [];
                for (const p of poppers) {
                    const display = getComputedStyle(p).display;
                    const r = p.getBoundingClientRect();
                    out.poppers.push({
                        cls: (p.className || '').slice(0, 100),
                        id: p.id || '',
                        display,
                        rect: { w: Math.round(r.w), h: Math.round(r.h) },
                        html: p.outerHTML.slice(0, 2000),
                    });
                }

                // 找所有 visible 的 el-dropdown 相关
                const drops = document.querySelectorAll('.el-dropdown, .el-dropdown-menu');
                out.dropdowns = [];
                for (const d of drops) {
                    out.dropdowns.push({
                        cls: (d.className || '').slice(0, 80),
                        text: (d.innerText || '').trim().slice(0, 300),
                        html: d.outerHTML.slice(0, 2000),
                    });
                }

                return out;
            }
        """)

        log.info("\n=== hover 后出现的 poppers ===")
        for p in hover_result.get('poppers', []):
            log.info(f"  display={p['display']} cls={p['cls'][:60]}")
            log.info(f"  html: {p['html'][:500]}")

        log.info("\n=== el-dropdown 内容 ===")
        for d in hover_result.get('dropdowns', []):
            log.info(f"  cls={d['cls']}")
            log.info(f"  text='{d['text']}'")
            log.info(f"  html: {d['html'][:500]}")

        # ===== 3. 存完整输出 =====
        PROBE_OUT.parent.mkdir(parents=True, exist_ok=True)
        with open(PROBE_OUT, "w", encoding="utf-8") as f:
            json.dump({"vue_deep": vue_deep, "hover_result": hover_result}, f, ensure_ascii=False, indent=2)

        log.warning("\n⚠️ 浏览器保持打开 120 秒，手动观察页面，看看哪里有切换岗位的地方")
        await asyncio.sleep(120)
    finally:
        await browser.close()
        await pw.stop()


if __name__ == "__main__":
    asyncio.run(main())