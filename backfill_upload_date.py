"""补填历史钉钉表记录的 upload_date 字段

昨天（2026-06-18）跑的 pipeline 推了 160 条记录到钉钉表，
当时 upload_date (2AMnc9H) 字段未填充，现在补填。
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from lib.config_loader import load_config
from lib.logger import setup_logger
from lib.sftp_client import SFTPClient

log = setup_logger()

UPLOAD_DATE_FIELD = "2AMnc9H"  # upload_date fieldId


def query_all_records(sftp, base_id: str, table_id: str) -> list[dict]:
    """翻页查询钉钉表所有记录，返回 [{recordId, cells}]"""
    all_records: list[dict] = []
    cursor = ""
    page_no = 0
    while True:
        page_no += 1
        cur_arg = f"--cursor {cursor} " if cursor else ""
        cmd = (
            f"dws aitable record query "
            f"--base-id {base_id} "
            f"--table-id {table_id} "
            f"--page-size 100 "
            f"{cur_arg}"
            f"-f json"
        )
        out, err, rc = sftp.run_command(cmd)
        if rc != 0:
            log.error(f"query 失败 page={page_no}: rc={rc} err={err[:300]}")
            break
        try:
            obj = json.loads(out)
        except Exception as e:
            log.error(f"解析失败 page={page_no}: {e}")
            break
        data = obj.get("data") or {}
        records = data.get("records") or data.get("items") or []
        if isinstance(data, list):
            records = data
        for r in records:
            rid = r.get("recordId") or r.get("id") or r.get("record_id")
            cells = r.get("cells") or r.get("fields") or {}
            if rid:
                all_records.append({"recordId": rid, "cells": cells})
        next_cursor = data.get("nextCursor") or data.get("nextToken") or ""
        log.info(f"  query page={page_no}, fetched={len(records)}, total={len(all_records)}, next={next_cursor[:8]}")
        if not records or not next_cursor:
            break
        cursor = next_cursor
        if page_no > 50:
            log.warning("分页超过 50 页，安全退出")
            break
    return all_records


def main():
    cfg = load_config()
    base_id = cfg.get("dingtalk", {}).get("base_id", "")
    table_id = cfg.get("dingtalk", {}).get("table_id", "")
    if not base_id or not table_id:
        log.error("配置缺失 dingtalk.base_id / table_id")
        sys.exit(1)

    # 要填写的日期：2026-06-18（昨天跑 pipeline 的日期）
    target_date = "2026-06-18"

    records_file = "/tmp/backfill_upload_date.json"

    with SFTPClient() as sftp:
        # 1. 查询所有记录
        log.info(f"查询钉钉表所有记录 (base={base_id} table={table_id})")
        all_records = query_all_records(sftp, base_id, table_id)
        log.info(f"共查到 {len(all_records)} 条记录")

        # 2. 筛选出 upload_date 为空的记录
        to_update = []
        for r in all_records:
            rid = r["recordId"]
            cells = r.get("cells") or {}
            existing = cells.get(UPLOAD_DATE_FIELD)
            if not existing:
                to_update.append(rid)

        if not to_update:
            log.info("所有记录已有 upload_date，无需补填")
            return

        log.info(f"需补填 {len(to_update)} 条记录的 upload_date")

        # 3. 分批更新（dws 每次最多 100 条）
        BATCH = 100
        total_ok = 0
        total_fail = 0
        for start in range(0, len(to_update), BATCH):
            chunk = to_update[start : start + BATCH]
            # 构建 records update 格式：[{"recordId": "...", "cells": {"fieldId": value}}]
            update_records = []
            for rid in chunk:
                update_records.append({
                    "recordId": rid,
                    "cells": {UPLOAD_DATE_FIELD: target_date},
                })

            chunk_file = f"{records_file}_{start}.json"
            # 写本地临时文件 → SFTP 上传
            local_tmp = Path(__file__).resolve().parent / f".backfill_chunk_{start}.json"
            with open(local_tmp, "w", encoding="utf-8") as f:
                json.dump(update_records, f, ensure_ascii=False)
            sftp._sftp.put(str(local_tmp), chunk_file)
            local_tmp.unlink()

            cmd = (
                f"dws aitable record update "
                f"--base-id {base_id} "
                f"--table-id {table_id} "
                f"--records-file {chunk_file} "
                f"-f json"
            )
            out, err, rc = sftp.run_command(cmd)
            if rc != 0:
                log.error(f"update 失败 chunk={start}: rc={rc} err={err[:300]}")
                total_fail += len(chunk)
                continue

            try:
                obj = json.loads(out)
            except Exception as e:
                log.error(f"解析 update 输出失败 chunk={start}: {e}")
                total_fail += len(chunk)
                continue

            data = obj.get("data") or {}
            updated_ids = data.get("updatedRecordIds") or data.get("recordIds") or []
            n_updated = len(updated_ids)
            total_ok += n_updated
            if n_updated < len(chunk):
                total_fail += len(chunk) - n_updated
            log.info(f"  chunk start={start}: {n_updated}/{len(chunk)} 条已更新")

        log.info(f"✅ 补填完成: {total_ok} 条成功, {total_fail} 条失败")


if __name__ == "__main__":
    main()