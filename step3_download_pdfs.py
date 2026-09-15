"""Step 3: 下载 PDF → D:\\简历信息\\{userid}.pdf"""
import argparse
import asyncio
import json
import sys
from datetime import date
from pathlib import Path

from lib.config_loader import load_config
from lib.login import new_logged_in_context, verify_login
from lib.logger import setup_logger
from lib.pdf_exporter import export_batch, get_pdf_dir

log = setup_logger()


def main():
    parser = argparse.ArgumentParser(description="Step 3: 下载 PDF")
    parser.add_argument("--date", help="pipeline 日期目录（默认今天）")
    parser.add_argument("--concurrency", type=int, default=5)
    parser.add_argument("--limit", type=int, help="限制下载数（调试用）")
    args = parser.parse_args()

    cfg = load_config()
    output_root = Path(cfg.get("pipeline", {}).get("output_root", r"D:\简历信息\pipeline"))
    output_dir = output_root / (args.date or str(date.today()))
    step2 = output_dir / "step2_scored.json"
    if not step2.exists():
        log.error(f"未找到 {step2}；请先跑 step2")
        sys.exit(1)

    pdf_dir = get_pdf_dir()
    log.info(f"PDF 输出目录: {pdf_dir}")

    with open(step2, "r", encoding="utf-8") as f:
        scored = json.load(f)

    # 收集所有 (userid, job_id, request_id, from_module)
    tasks_meta: list[dict] = []
    seen_uids: set[str] = set()
    for pos, cands in scored.items():
        for c in cands:
            uid = c.get("userid")
            # 跳过假 userid（指纹格式 "姓名__YYYY-MM"）
            if not uid or "__" in str(uid) or not str(uid).isdigit():
                continue
            if uid in seen_uids:
                continue
            seen_uids.add(uid)
            tasks_meta.append({
                "userid": uid,
                "job_id": c.get("job_id", ""),
                "request_id": c.get("requestid", ""),
                "from_module": c.get("from_module") or "foundTalentSerachCommon",
            })

    if args.limit:
        tasks_meta = tasks_meta[: args.limit]
    log.info(f"待下载 {len(tasks_meta)} 份 PDF")

    async def run():
        # 登录预检
        log.info("🔐 登录预检...")
        ok = await verify_login(cfg)
        if not ok:
            log.error("❌ 51job 登录预检失败，无法下载 PDF")
            return
        log.info("✅ 登录预检通过")

        browser, context, page, p = await new_logged_in_context()
        try:
            results = await export_batch(page, tasks_meta, concurrency=args.concurrency, pdf_dir=pdf_dir)
            ok = sum(1 for v in results.values() if v)
            fail = sum(1 for v in results.values() if not v)
            log.info(f"✅ 成功 {ok} / 失败 {fail}")

            # 写索引
            index = {
                "pdf_dir": str(pdf_dir),
                "total": len(tasks_meta),
                "success_count": ok,
                "fail_count": fail,
                "results": results,
            }
            idx_file = output_dir / "step3_pdf_index.json"
            with open(idx_file, "w", encoding="utf-8") as f:
                json.dump(index, f, ensure_ascii=False, indent=2)
            log.info(f"索引写入 {idx_file}")

            failures = [uid for uid, v in results.items() if not v]
            if failures:
                fail_file = output_dir / "step3_failures.json"
                with open(fail_file, "w", encoding="utf-8") as f:
                    json.dump(failures, f, ensure_ascii=False, indent=2)
                log.warning(f"失败 {len(failures)} 条 → {fail_file}")

            # 输出核验：成功率 < 70% 视为异常
            success_rate = ok / max(1, len(tasks_meta))
            if success_rate < 0.70:
                log.error(f"❌ step3 PDF 下载成功率 {success_rate:.0%} < 70%，禁止继续 step4")
                sys.exit(2)
            log.info(f"✅ step3 输出核验通过（成功率 {success_rate:.0%}）")
        finally:
            await browser.close()
            await p.stop()

    asyncio.run(run())


if __name__ == "__main__":
    main()