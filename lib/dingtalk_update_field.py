"""钉钉 AI 表格记录字段批量回写

用途：step6 打完招呼后，把 candidates.say_hi_status 同步到钉钉 AI 表格
对应字段：用户已手动添加的「打招呼状态」单选字段

接口：PUT https://api.dingtalk.com/v1.0/aitable/bases/{baseId}/tables/{tableId}/records
  body: { "records": [{"recordId": "rec_xx", "fields": {"打招呼状态": "已打"}}, ...] }
"""
import sys
import time
from pathlib import Path
from typing import Optional

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import httpx

from lib.config_loader import load_config
from lib.dingtalk_client import DingTalkAIClient
from lib.logger import setup_logger

log = setup_logger()


# 状态码 → 钉钉单选选项（用户已在表中手动建好这几个选项）
STATUS_LABEL_MAP = {
    0: "未打",
    1: "已打",
    2: "已沟通",
    3: "失败",
    4: "点数耗尽",
}


class DingTalkRecordUpdater:
    def __init__(self):
        self.client = DingTalkAIClient()
        cfg = load_config()
        step6_cfg = cfg.get("step6_say_hi", {})
        self.batch_size = step6_cfg.get("dingtalk_writeback_batch", 50)
        self.interval = step6_cfg.get("dingtalk_writeback_interval_sec", 0.5)
        self.field_name = step6_cfg.get("dingtalk_field_say_hi_status", "打招呼状态")
        self._base_url = "https://api.dingtalk.com"

    def update_records(self, updates: list[dict], max_retries: int = 3) -> dict:
        """批量更新记录字段

        updates: [{"record_id": "rec_xx", "status": 1, "userid": "..."} , ...]
        Returns: {"success": int, "fail": int, "failures": [..]}
        """
        if not updates:
            return {"success": 0, "fail": 0, "failures": []}

        base_id = self.client.base_id
        table_id = self.client.table_id
        if not base_id or not table_id:
            log.error("❌ DingTalk base_id/table_id 未配置，跳过回写")
            return {"success": 0, "fail": len(updates), "failures": updates}

        url = f"{self._base_url}/v1.0/aitable/bases/{base_id}/tables/{table_id}/records"
        success = 0
        failures: list[dict] = []

        for i in range(0, len(updates), self.batch_size):
            chunk = updates[i : i + self.batch_size]
            records = []
            for u in chunk:
                rec_id = u.get("record_id")
                status = u.get("status", 0)
                if not rec_id:
                    failures.append(u)
                    continue
                records.append({
                    "recordId": rec_id,
                    "fields": {self.field_name: STATUS_LABEL_MAP.get(status, "未打")},
                })

            if not records:
                continue

            ok = False
            last_err = ""
            for attempt in range(max_retries):
                try:
                    resp = httpx.put(
                        url,
                        headers=self.client._headers(),
                        json={"records": records},
                        timeout=60,
                    )
                    if resp.status_code == 200:
                        success += len(records)
                        ok = True
                        break
                    last_err = f"HTTP {resp.status_code}: {resp.text[:200]}"
                    log.warning(f"批次 {i // self.batch_size + 1} 第 {attempt + 1} 次失败: {last_err}")
                    time.sleep(1 + attempt)
                except Exception as e:
                    last_err = str(e)
                    log.warning(f"批次 {i // self.batch_size + 1} 第 {attempt + 1} 次异常: {e}")
                    time.sleep(1 + attempt)

            if not ok:
                log.error(f"❌ 批次 {i // self.batch_size + 1} 终极失败: {last_err}")
                failures.extend(chunk)

            time.sleep(self.interval)

        log.info(f"✅ 钉钉回写完成: success={success}, fail={len(failures)}")
        return {"success": success, "fail": len(failures), "failures": failures}


if __name__ == "__main__":
    updater = DingTalkRecordUpdater()
    log.info(f"DingTalkRecordUpdater 初始化 ok，字段名 = {updater.field_name}")
