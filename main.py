"""主入口：一键跑完 Step 1-6

Usage:
    python main.py                     # 全流程
    python main.py --step 6            # 只跑打招呼
    python main.py --step 6 --max 10   # 打 10 个
    python main.py --position "店长" --scrape 50 --select 10
    python main.py --skip 4 5          # 跳过 step4/5
"""
import argparse
import asyncio
import os
import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent

# Bootstrap: 让 main.py 能找到 lib 包
sys.path.insert(0, str(PROJECT_ROOT))

from lib.config_loader import load_config
from lib.login import verify_login
from lib.logger import setup_logger

log = setup_logger()

STEP_SCRIPTS = {
    1: "step1_scrape_candidates.py",
    2: "step2_score_candidates.py",
    3: "step3_download_pdfs.py",
    4: "step4_upload_pdfs.py",
    5: "step5_publish_to_dingtalk.py",
    6: "step6_say_hi.py",
}


def run_step(step_num: int, extra_args: list[str] = None) -> bool:
    script = PROJECT_ROOT / STEP_SCRIPTS[step_num]
    cmd = [sys.executable, str(script)] + (extra_args or [])
    print(f"\n========== Step {step_num}: {script.name} ==========")
    result = subprocess.run(cmd, cwd=str(PROJECT_ROOT), env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    return result.returncode == 0


def main():
    parser = argparse.ArgumentParser(description="简历智能爬取与筛选 — 主入口")
    parser.add_argument("--position", help="只跑单个岗位")
    parser.add_argument("--scrape", type=int, default=300, help="每岗位抓取数")
    parser.add_argument("--select", type=int, default=30, help="每岗位筛取数")
    parser.add_argument("--max-age", type=int, help="年龄硬过滤阈值，>=该年龄剔除（20-70，默认 36）")
    parser.add_argument("--step", type=int, choices=[1, 2, 3, 4, 5, 6], help="只跑某一个 step")
    parser.add_argument("--skip", type=int, nargs="+", default=[], help="跳过的 step 列表，如 --skip 4 5")
    parser.add_argument("--no-force-login", action="store_true", help="step1 不清理旧登录态，仅校验当前登录是否有效")
    parser.add_argument("--skip-step2-filter", action="store_true", help="step6 跳过「当天 step2 名单」限制，重打历史 failed")
    args = parser.parse_args()

    if not (1 <= args.scrape <= 1000):
        print("[FAIL] --scrape 必须在 1-1000")
        return
    if not (1 <= args.select <= 100):
        print("[FAIL] --select 必须在 1-100")
        return
    if args.max_age is not None and not (20 <= args.max_age <= 70):
        print("[FAIL] --max-age 必须在 20-70")
        return

    common: list[str] = []  # 全局参数（--position 只传给 step1，因为后续 step 处理 step1 输出）

    steps_to_run = [args.step] if args.step else [1, 2, 3, 4, 5, 6]

    # ============ 登录预检（Step1 内部会强制刷新登录态；这里只处理单独跑 step3/6）============
    if any(s in steps_to_run and s not in args.skip for s in (3, 6)) and not (1 in steps_to_run and 1 not in args.skip):
        cfg = load_config()
        log.info("🔐 执行登录预检...")
        try:
            ok = asyncio.run(verify_login(cfg))
            if not ok:
                log.error("❌ 登录预检失败，用户取消或超时")
                sys.exit(1)
            log.info("✅ 登录预检通过")
        except Exception as e:
            log.error(f"❌ 登录预检异常: {e}")
            sys.exit(1)

    failed: list[int] = []
    for s in steps_to_run:
        if s in args.skip:
            print(f"[SKIP] step {s}")
            continue
        extra = common.copy()
        if s == 1:
            extra += ["--limit", str(args.scrape)]
            if args.position:
                extra += ["--position", args.position]
            if args.no_force_login:
                extra += ["--no-force-login"]
            if args.max_age is not None:
                extra += ["--max-age", str(args.max_age)]
        if s == 2:
            extra += ["--select", str(args.select)]
            if args.max_age is not None:
                extra += ["--max-age", str(args.max_age)]
        if s == 6 and args.skip_step2_filter:
            extra += ["--skip-step2-filter"]
        ok = run_step(s, extra)
        if not ok:
            failed.append(s)
            print(f"[FAIL] Step {s} 失败")
            if not args.step:
                break

    if failed:
        print(f"\n[FAIL] 失败的 step: {failed}")
        sys.exit(1)
    print("\n[OK] 全部完成")


if __name__ == "__main__":
    main()