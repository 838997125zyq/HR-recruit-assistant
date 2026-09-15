"""一键重置 candidates 表的 say_hi_status

默认行为：把 status=3（failed）和 status=4（quota_empty）的候选人重置为 0（未发送），
让下次 `--step 6` 能自动重试。

用法：
    python D:/resume-crawler/reset_say_hi_status.py            # 重置 status IN (3,4) → 0
    python D:/resume-crawler/reset_say_hi_status.py --status 3  # 只重置 status=3
    python D:/resume-crawler/reset_say_hi_status.py --all       # 重置所有非 1/2 的 status → 0
    python D:/resume-crawler/reset_say_hi_status.py --today-step2  # 只重置当天 step2 名单里的 failed/quota_empty
    python D:/resume-crawler/reset_say_hi_status.py --today-created  # 只重置今天 created_at 的 failed/quota_empty
    python D:/resume-crawler/reset_say_hi_status.py --dry-run    # 只查询不更新
"""
import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import pymysql

from lib.config_loader import load_config
from lib.db import get_connection
from lib.logger import setup_logger

log = setup_logger()


def _load_today_step2_userids(cfg: dict) -> set[str]:
    """读取当天 step2_scored.json，返回所有 userid 集合"""
    output_root = Path(cfg.get("pipeline", {}).get("output_root", r"D:\简历信息\pipeline"))
    step2_path = output_root / datetime.now().strftime("%Y-%m-%d") / "step2_scored.json"
    if not step2_path.exists():
        raise FileNotFoundError(f"未找到当天 step2 文件: {step2_path}")
    with open(step2_path, "r", encoding="utf-8") as f:
        data = json.load(f)
    uids: set[str] = set()
    for pos, cands in data.items():
        if not isinstance(cands, list):
            continue
        for c in cands:
            uid = str(c.get("userid") or "").strip()
            if uid:
                uids.add(uid)
    return uids


def main():
    parser = argparse.ArgumentParser(description="重置 say_hi_status")
    parser.add_argument("--status", type=int, nargs="+",
                        help="只重置指定 status（如 --status 3 4）")
    parser.add_argument("--all", action="store_true",
                        help="重置所有非 sent/already_chatted 的状态（即 status NOT IN (1,2) → 0）")
    parser.add_argument("--today-step2", action="store_true",
                        help="只重置当天 step2 已筛选名单里 status IN (3,4) 的候选人")
    parser.add_argument("--today-created", action="store_true",
                        help="只重置今天 created_at 的 status IN (3,4) 候选人（即今天新推到钉钉但打招呼失败的）")
    parser.add_argument("--dry-run", action="store_true",
                        help="只查询不更新")
    args = parser.parse_args()

    cfg = load_config()

    # 基础过滤
    if args.all:
        base_where = "say_hi_status NOT IN (0, 1, 2)"
    elif args.status:
        base_where = f"say_hi_status IN ({','.join(str(s) for s in args.status)})"
    else:
        # 默认：重置 failed(3) + quota_empty(4)
        base_where = "say_hi_status IN (3, 4)"

    # 名单过滤
    step2_uids: set[str] = set()
    if args.today_step2:
        step2_uids = _load_today_step2_userids(cfg)
        if not step2_uids:
            log.error("当天 step2 名单为空，无法重置")
            return
        log.info(f"📋 当天 step2 名单共 {len(step2_uids)} 个候选人")

    today_created_filter = ""
    today_created_params: tuple = ()
    if args.today_created:
        today = datetime.now().strftime("%Y-%m-%d")
        today_created_filter = " AND DATE(created_at)=%s"
        today_created_params = (today,)
        log.info(f"📋 限定 created_at = {today}")

    with get_connection() as conn:
        with conn.cursor(pymysql.cursors.DictCursor) as cur:
            # 先查询匹配情况
            if step2_uids:
                # 用 IN 列表查（名单不大，几十个）
                placeholders = ",".join(["%s"] * len(step2_uids))
                sql_select = (
                    f"SELECT say_hi_status, COUNT(*) AS n FROM candidates "
                    f"WHERE {base_where}{today_created_filter} AND userid IN ({placeholders}) "
                    f"GROUP BY say_hi_status"
                )
                cur.execute(sql_select, today_created_params + tuple(step2_uids))
            else:
                cur.execute(
                    f"SELECT say_hi_status, COUNT(*) AS n FROM candidates "
                    f"WHERE {base_where}{today_created_filter} GROUP BY say_hi_status",
                    today_created_params,
                )
            rows = cur.fetchall()

            if not rows:
                log.info(f"没有匹配 {base_where} 的记录，无需重置")
                return
            log.info(f"匹配 {base_where}：")
            total = 0
            for r in rows:
                log.info(f"  status={r['say_hi_status']}: {r['n']} 条")
                total += r['n']
            log.info(f"  合计 {total} 条")

            if args.dry_run:
                log.info("--dry-run 模式，不更新")
                return

            if step2_uids:
                placeholders = ",".join(["%s"] * len(step2_uids))
                sql_update = (
                    f"UPDATE candidates SET say_hi_status=0, say_hi_at=NULL "
                    f"WHERE {base_where}{today_created_filter} AND userid IN ({placeholders})"
                )
                cur.execute(sql_update, today_created_params + tuple(step2_uids))
            else:
                cur.execute(
                    f"UPDATE candidates SET say_hi_status=0, say_hi_at=NULL "
                    f"WHERE {base_where}{today_created_filter}",
                    today_created_params,
                )
            affected = cur.rowcount
        conn.commit()

    log.info(f"✅ 已重置 {affected} 条候选人 say_hi_status → 0（未发送）")
    log.info(f"   现在可以重新运行：python D:/resume-crawler/main.py --step 6")


if __name__ == "__main__":
    main()
