"""探测 51job ehire 列表 Vue itemsForShow 真实字段名"""
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from lib.login import new_logged_in_context
from lib.logger import setup_logger

log = setup_logger()


async def main():
    browser, ctx, page, pw = await new_logged_in_context(headless=False)
    try:
        await page.goto("https://ehire.51job.com/Revision/Talent/Search", wait_until="domcontentloaded")
        log.info("浏览器打开了。请在浏览器里：")
        log.info("  1) 选一个岗位（任意岗位都可以）触发列表加载")
        log.info("  2) 等列表里出现 ≥1 条候选人")
        log.info("  3) 不要刷新/不要切页")
        input("【就绪后】回车继续探测：")

        # 等当前 frame 稳定（避免再次 navigation）
        try:
            await page.wait_for_load_state("networkidle", timeout=5000)
        except Exception:
            pass

        # 二次确认：让用户敲 yes，避免回车那一刻还在跳转
        confirm = input("【二次确认】列表已稳定显示？输入 yes 回车执行探测：").strip().lower()
        if confirm != "yes":
            log.warning("已取消")
            return

        log.info(f"当前 URL: {page.url}")

        result = await page.evaluate(
            """() => {
                const tsc = document.querySelector('.talent-search-container');
                if (!tsc) return {err: 'no .talent-search-container'};
                if (!tsc.__vue__) return {err: 'no Vue instance on container'};
                const vm = tsc.__vue__;
                const items = (vm.$data && vm.$data.itemsForShow) || [];
                if (!items.length) return {err: 'itemsForShow empty', count: 0};
                const sample = items[0];
                const keys_top = Object.keys(sample);
                const keys_bi = sample.base_info ? Object.keys(sample.base_info) : null;
                const keys_rwi = sample.recent_work_info ? Object.keys(sample.recent_work_info) : null;
                const keys_ji = sample.job_intention ? Object.keys(sample.job_intention) : null;
                // 把 3 个对象的全部值（不是 key）也一起 dump，便于看真实字段名和值
                return {
                    count: items.length,
                    keys_top, keys_bi, keys_rwi, keys_ji,
                    base_info: sample.base_info,
                    recent_work_info: sample.recent_work_info,
                    job_intention: sample.job_intention,
                    // 再多 dump 2 条样本以防第一条数据异常
                    sample_bi_2: items[1] && items[1].base_info,
                    sample_rwi_2: items[1] && items[1].recent_work_info,
                };
            }"""
        )

        out_path = Path("D:/简历信息/_probe_vue_fields.json")
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        log.info(f"已写入 {out_path}")
        print(json.dumps(result, ensure_ascii=False, indent=2)[:6000])
        input("按回车关闭浏览器：")
    finally:
        try:
            await ctx.close()
        except Exception:
            pass
        try:
            await browser.close()
        except Exception:
            pass
        await pw.stop()


if __name__ == "__main__":
    asyncio.run(main())
