"""Step 4: SFTP 上传 PDF 到云服务器"""
import argparse
import json
import sys
from datetime import date
from pathlib import Path

from lib.config_loader import load_config
from lib.logger import setup_logger
from lib.sftp_client import SFTPClient

log = setup_logger()


def main():
    parser = argparse.ArgumentParser(description="Step 4: SFTP 上传")
    parser.add_argument("--date", help="pipeline 日期目录（默认今天）")
    args = parser.parse_args()

    cfg = load_config()
    if not cfg.get("sftp", {}).get("password"):
        log.error("SFTP_PASSWORD 未配置；请在 config/.env 设置")
        sys.exit(1)

    output_root = Path(cfg.get("pipeline", {}).get("output_root", r"D:\简历信息\pipeline"))
    output_dir = output_root / (args.date or str(date.today()))
    step3_idx = output_dir / "step3_pdf_index.json"
    if not step3_idx.exists():
        log.error(f"未找到 {step3_idx}；请先跑 step3")
        sys.exit(1)

    with open(step3_idx, "r", encoding="utf-8") as f:
        idx = json.load(f)
    results = idx.get("results", {})
    pdf_dir = Path(idx.get("pdf_dir", r"D:\简历信息"))

    success = fail = 0
    remote_paths: dict[str, str] = {}

    with SFTPClient() as sftp:
        sftp.ensure_remote_dir()
        for uid, local_str in results.items():
            if not local_str:
                fail += 1
                continue
            local = Path(local_str)
            if not local.exists():
                log.warning(f"本地文件不存在: {local}")
                fail += 1
                continue
            try:
                remote_path = sftp.upload(local)
                remote_paths[uid] = remote_path
                success += 1
            except Exception as e:
                log.error(f"上传失败 {uid}: {e}")
                fail += 1

        # 写索引
        index = {
            "success_count": success,
            "fail_count": fail,
            "remote_paths": remote_paths,
        }
        out_file = output_dir / "step4_upload_index.json"
        with open(out_file, "w", encoding="utf-8") as f:
            json.dump(index, f, ensure_ascii=False, indent=2)
        log.info(f"✅ 上传 {success} / 失败 {fail} → {out_file}")

        # 探测 DWS cli
        log.info("--- 探测 DWS cli ---")
        out, err, rc = sftp.run_command("which dws || echo NOT_FOUND; ls /usr/local/bin/ | head -20")
        log.info(f"dws probe: rc={rc}\n{out}\n{err}")

    # 输出核验：成功率 < 90%
    total = success + fail
    success_rate = success / max(1, total)
    if total > 0 and success_rate < 0.90:
        log.error(f"❌ step4 SFTP 上传成功率 {success_rate:.0%} < 90%，禁止继续 step5")
        sys.exit(2)
    log.info(f"✅ step4 输出核验通过（成功率 {success_rate:.0%}）")


if __name__ == "__main__":
    main()