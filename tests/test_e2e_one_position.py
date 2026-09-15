"""test_e2e_one_position.py: 跑 1 个岗位完整流程（小规模）

跑：抓 20 → 评分 → 筛前 5
不下载 PDF、不推钉钉（那些是 stage 3-5）
"""
import asyncio
import json
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


async def main():
    from lib.config_loader import load_config
    from lib.deduplicator import deduplicate_and_assign
    from lib.login import new_logged_in_context
    from lib.logger import setup_logger
    from lib.scorer import total_score
    from lib.scraper import scrape_position

    log = setup_logger()
    cfg = load_config()
    log.info("=== E2E 测试：抖音快手运营经理（20 条）===")

    # 启动 Playwright
    browser, context, page, p = await new_logged_in_context()
    try:
        cands = await scrape_position(
            page,
            position="抖音快手运营经理",
            jd_keywords=["抖音", "快手", "运营"],
            target_count=20,
            exclude_tags=cfg.get("pipeline", {}).get("exclude_tags", []),
        )
        assert len(cands) > 0, "未抓到任何候选人"
        log.info(f"抓取成功: {len(cands)} 条")

        # 评分
        for c in cands:
            scores = total_score(
                c,
                jd_keywords=["抖音", "快手", "运营"],
                work_years_min=2,
                salary_range=(6000, 15000),
            )
            c.update(scores)
            c["total_score"] = sum(scores.values())
            c["job_position"] = "抖音快手运营经理"
        scored_by_pos = {"抖音快手运营经理": cands}
        result = deduplicate_and_assign(scored_by_pos, target_count=5)
        log.info(f"筛前 5: {len(result['抖音快手运营经理'])} 条")

        # 写测试输出
        out_dir = Path(r"D:\简历信息\pipeline\e2e_test")
        out_dir.mkdir(parents=True, exist_ok=True)
        out_file = out_dir / f"e2e_{date.today()}.json"
        with open(out_file, "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
        log.info(f"测试输出: {out_file}")
        log.info("✅ E2E 通过")
    finally:
        await browser.close()
        await p.stop()


if __name__ == "__main__":
    asyncio.run(main())