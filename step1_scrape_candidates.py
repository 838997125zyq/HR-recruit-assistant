"""Step 1: 51job 抓取 → step1_candidates_<position>.json"""
import argparse
import asyncio
import json
import sys
from datetime import date
from pathlib import Path

from lib.config_loader import load_config
from lib.login import new_logged_in_context, verify_login
from lib.logger import setup_logger
from lib.recruitment_requirements import load_recruitment_positions
from lib.scraper import _LAST_ACTIVE_STATS, scrape_position

log = setup_logger()


# 抓取后必须达标的字段（缺失率超阈值就告警/失败）
CRITICAL_FIELDS = {
    "userid": 0.05,           # 几乎不能缺
    "name": 0.05,
    "recent_position": 0.30,  # 有些候选人确实没填
    "years": 0.30,
    "recent_company": 0.30,
}


def _is_empty(v) -> bool:
    if v is None:
        return True
    if isinstance(v, str) and not v.strip():
        return True
    if isinstance(v, (list, dict)) and not v:
        return True
    return False


def write_active_report(output_dir: Path) -> None:
    """跨岗位汇总活跃文案诊断，写 step1_active_report.json 并 log 命中率。

    数据来源：lib.scraper._LAST_ACTIVE_STATS（本次进程内 scrape_position 调用累计）。
    """
    stats = dict(_LAST_ACTIVE_STATS)
    if not stats:
        log.info("活跃度诊断：本次未抓任何岗位，跳过汇总")
        return

    global_kept: dict[str, int] = {}
    global_dropped: dict[str, int] = {}
    per_position: dict[str, dict] = {}
    for pos, s in stats.items():
        for t, n in (s.get("kept_counter") or {}).items():
            global_kept[t] = global_kept.get(t, 0) + n
        for t, n in (s.get("dropped_counter") or {}).items():
            global_dropped[t] = global_dropped.get(t, 0) + n
        kept_n = s.get("kept_total", 0)
        dropped_n = s.get("dropped_total", 0)
        total = kept_n + dropped_n
        empty_n = (s.get("kept_counter") or {}).get("(空)", 0)
        labeled = total - empty_n
        per_position[pos] = {
            "kept_total": kept_n,
            "dropped_total": dropped_n,
            "filtered_inactive": s.get("filtered_inactive", 0),
            "empty_active_text": empty_n,
            "labeled_total": labeled,
            "hit_rate": round(labeled / total, 4) if total else None,
            "drop_rate": round(dropped_n / total, 4) if total else None,
        }

    total_kept = sum(global_kept.values())
    total_dropped = sum(global_dropped.values())
    total_all = total_kept + total_dropped
    empty_total = global_kept.get("(空)", 0)
    labeled_total = total_all - empty_total

    log.info("==== 活跃度命中率全局汇总 ====")
    log.info(
        f"总样本 {total_all}：入选 {total_kept}（含空文案 {empty_total}），剔除 {total_dropped}；"
        f"有效文案比例 {labeled_total}/{total_all} = "
        f"{(labeled_total / total_all * 100) if total_all else 0:.1f}%"
    )
    if total_all:
        log.info(
            f"剔除占比（一月外）{total_dropped}/{total_all} = "
            f"{total_dropped / total_all * 100:.1f}%"
        )
    if global_kept:
        top_kept = sorted(global_kept.items(), key=lambda x: -x[1])[:10]
        log.info("保留侧 Top10: " + ", ".join(f"{t}×{n}" for t, n in top_kept))
    if global_dropped:
        top_dropped = sorted(global_dropped.items(), key=lambda x: -x[1])[:10]
        log.info("剔除侧 Top10: " + ", ".join(f"{t}×{n}" for t, n in top_dropped))

    report = {
        "generated_at": str(date.today()),
        "global": {
            "kept_total": total_kept,
            "dropped_total": total_dropped,
            "empty_active_text": empty_total,
            "labeled_total": labeled_total,
            "hit_rate": round(labeled_total / total_all, 4) if total_all else None,
            "drop_rate": round(total_dropped / total_all, 4) if total_all else None,
            "kept_top": sorted(global_kept.items(), key=lambda x: -x[1]),
            "dropped_top": sorted(global_dropped.items(), key=lambda x: -x[1]),
        },
        "per_position": per_position,
    }
    out = output_dir / "step1_active_report.json"
    try:
        with open(out, "w", encoding="utf-8") as f:
            json.dump(report, f, ensure_ascii=False, indent=2)
        log.info(f"活跃度诊断已写入 {out}")
    except Exception as e:
        log.warning(f"写入活跃度诊断失败（不影响主流程）: {e}")


def validate_step1_candidates(cands: list[dict], position: str) -> tuple[bool, dict]:
    """对单个岗位抓取结果做字段核验。

    Returns: (ok, report)
        ok=False 表示核验未通过（关键字段缺失率超阈值）
        report 是各字段缺失率字典
    """
    n = len(cands)
    report: dict[str, dict] = {"total": n, "fields": {}}
    if n == 0:
        return False, report
    failed = []
    for field, threshold in CRITICAL_FIELDS.items():
        missing = sum(1 for c in cands if _is_empty(c.get(field)))
        rate = missing / n
        report["fields"][field] = {"missing": missing, "rate": round(rate, 3), "threshold": threshold}
        if n >= 20 and rate > threshold:
            failed.append(f"{field}={missing}/{n}({rate:.0%})>阈值{threshold:.0%}")
    if failed:
        log.error(f"❌ [{position}] 字段核验未通过: {'; '.join(failed)}")
        return False, report
    log.info(f"✅ [{position}] 字段核验通过: " + ", ".join(
        f"{k}缺{v['rate']:.0%}" for k, v in report["fields"].items()
    ))
    return True, report



async def run(positions: list[dict], output_dir: Path, cfg: dict, force_login: bool = True):
    """抓取所有岗位的候选人"""
    target = cfg.get("pipeline", {}).get("scrape_per_position", 500)
    exclude_tags = cfg.get("pipeline", {}).get("exclude_tags", [])
    max_age = cfg.get("pipeline", {}).get("max_age", 36)

    # 拉取已打招呼/已沟通的 userid 集合，下沉到 scraper 过滤
    contacted_uids: set[str] = set()
    try:
        from lib.db import fetch_already_contacted_userids
        contacted_uids = fetch_already_contacted_userids()
        log.info(f"📋 已打招呼/已沟通 userid 集合: {len(contacted_uids)} 人（将在 Step1 抓取阶段剔除）")
    except Exception as e:
        log.warning(f"⚠️ 拉取已打招呼 userid 失败（Step1 不下沉该过滤）: {e}")

    log.info(f"📋 年龄硬过滤: >= {max_age} 岁剔除（在 Step1 抓取阶段执行）")

    if force_login:
        log.info("🔐 Step1 强制刷新 51job 登录态...")
    else:
        log.info("🔐 Step1 校验已登录 51job 会话...")
    ok = await verify_login(cfg, force_relogin=force_login)
    if not ok:
        raise RuntimeError("51job 登录刷新失败，无法继续抓取")
    log.info("✅ 51job 最新登录态已保存")

    browser, context, page, p = await new_logged_in_context()
    try:
        summary = []
        for pos in positions:
            position = pos["position"]
            keywords = pos.get("keywords", [])
            log.info(f"========== 抓取岗位: {position} ==========")
            try:
                cands = await scrape_position(
                    page,
                    position=position,
                    jd_keywords=keywords,
                    target_count=target,
                    exclude_tags=exclude_tags,
                    position_51job=pos.get("position_51job"),
                    max_age=max_age,
                    exclude_userids=contacted_uids,
                )
                # 补顶层 recent_company（核验关键字段）：优先 vue_recent_company，兜底 work_history[0].company
                for c in cands:
                    if not c.get("recent_company"):
                        wh0 = (c.get("work_history") or [{}])[0]
                        wh_company = wh0.get("company") if isinstance(wh0, dict) else ""
                        c["recent_company"] = c.get("vue_recent_company") or wh_company or ""
                # 写入 JSON（文件名去除 / \ : 等路径分隔符）
                safe_pos = position.replace("/", "_").replace("\\", "_").replace(":", "_")
                out_file = output_dir / f"step1_candidates_{safe_pos}.json"
                with open(out_file, "w", encoding="utf-8") as f:
                    json.dump(cands, f, ensure_ascii=False, indent=2)
                log.info(f"✅ {position}: 写入 {len(cands)} 条 → {out_file.name}")
                # 核验关键字段——核验失败也写文件（便于排查），但 summary 标 validation_failed
                ok, report = validate_step1_candidates(cands, position)
                summary.append({
                    "position": position,
                    "count": len(cands),
                    "file": str(out_file),
                    "headcount": pos.get("headcount", 1),
                    "qualification": pos.get("qualification", "")[:200],
                    "validation_passed": ok,
                    "field_report": report["fields"],
                })
            except Exception as e:
                log.error(f"❌ {position} 抓取失败: {e}")
                summary.append({"position": position, "count": 0, "error": str(e)})
        return summary
    finally:
        await browser.close()
        await p.stop()


def main():
    parser = argparse.ArgumentParser(description="Step 1: 51job 抓取")
    parser.add_argument("--position", help="只抓单个岗位（指定岗位名）")
    parser.add_argument("--limit", type=int, default=300, help="每岗位抓取数")
    parser.add_argument("--skip-existing", action="store_true", help="跳过已存在的 step1_candidates_*.json")
    parser.add_argument("--no-force-login", action="store_true", help="不清理旧登录态，仅校验当前登录是否有效")
    parser.add_argument("--max-age", type=int, default=None, help="年龄硬过滤阈值：>=该值剔除（不传则用 config.pipeline.max_age）")
    args = parser.parse_args()

    cfg = load_config()
    if args.max_age is not None:
        cfg.setdefault("pipeline", {})["max_age"] = args.max_age

    output_dir = Path(cfg.get("pipeline", {}).get("output_root", r"D:\简历信息\pipeline")) / str(date.today())
    output_dir.mkdir(parents=True, exist_ok=True)
    log.info(f"输出目录: {output_dir}")

    positions = load_recruitment_positions(cfg)
    # 过滤掉 skip 标记的岗位（如"暂时没有发"的储备岗）
    skipped_positions = [p for p in positions if p.get("skip")]
    positions = [p for p in positions if not p.get("skip")]
    if skipped_positions:
        log.info(f"⏭️ 过滤掉 {len(skipped_positions)} 个跳过岗位: {[p['position'] for p in skipped_positions]}")
    if args.position:
        positions = [p for p in positions if args.position in p["position"]]
        if not positions:
            log.error(f"未找到岗位: {args.position}")
            sys.exit(1)
    # 覆盖 limit
    if args.limit:
        cfg["pipeline"]["scrape_per_position"] = args.limit

    log.info(f"将抓取 {len(positions)} 个岗位: {[p['position'] for p in positions]}")
    if args.skip_existing:
        kept = []
        skipped = []
        for p in positions:
            safe_pos = p["position"].replace("/", "_").replace("\\", "_").replace(":", "_")
            if (output_dir / f"step1_candidates_{safe_pos}.json").exists():
                skipped.append(p["position"])
            else:
                kept.append(p)
        if skipped:
            log.info(f"⏭️ 跳过已存在 {len(skipped)} 个岗位: {skipped}")
        positions = kept
        if not positions:
            log.info("所有岗位均已抓取，无需运行")
            return
    summary = asyncio.run(run(positions, output_dir, cfg, force_login=not args.no_force_login))
    print(json.dumps(summary, ensure_ascii=False, indent=2))

    # ============ 活跃度命中率跨岗位汇总 ============
    write_active_report(output_dir)

    # 整体核验：任一岗位 validation_passed=False 都视为本次抓取异常
    failed_positions = [s["position"] for s in summary if not s.get("validation_passed", False)]
    if failed_positions:
        log.error(f"❌ 字段核验未通过的岗位: {failed_positions}")
        log.error("   step1 数据存在系统性字段缺失，禁止继续后续阶段；请先修 lib/scraper.py 的 Vue 字段映射")
        sys.exit(2)
    log.info(f"✅ {len(summary)} 个岗位字段核验全部通过，可继续 step2")


if __name__ == "__main__":
    main()