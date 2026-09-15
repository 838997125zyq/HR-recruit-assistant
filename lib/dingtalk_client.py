"""钉钉 AI 表格 OpenAPI 客户端（DWS cli 不可用时降级使用）

API 路径：
- 获取 access_token: /v1.0/oauth2/accessToken
- 批量新增记录: /v1.0/iml/batch/insert（base + table）
- 上传附件: /v1.0/storage/upload
"""
import asyncio
import sys
import time
from pathlib import Path
from typing import Any, Optional

# Bootstrap: 让 `python lib/dingtalk_client.py` 也能找到 lib 包
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import httpx

from lib.config_loader import load_config
from lib.logger import setup_logger

log = setup_logger()


class DingTalkAIClient:
    def __init__(self):
        cfg = load_config()
        dt = cfg.get("dingtalk", {})
        self.base_id = dt.get("base_id", "")
        self.table_id = dt.get("table_id", "")
        self.app_key = dt.get("app_key", "")
        self.app_secret = dt.get("app_secret", "")
        self._token: Optional[str] = None
        self._token_expires_at: float = 0
        self._base_url = "https://api.dingtalk.com"

    def _ensure_token(self) -> str:
        if self._token and time.time() < self._token_expires_at - 60:
            return self._token
        url = f"{self._base_url}/v1.0/oauth2/accessToken"
        resp = httpx.post(
            url,
            json={"appKey": self.app_key, "appSecret": self.app_secret},
            timeout=15,
        )
        resp.raise_for_status()
        data = resp.json()
        self._token = data["accessToken"]
        self._token_expires_at = time.time() + data.get("expireIn", 7200)
        log.info(f"✅ Got DingTalk access_token (expires in {data.get('expireIn')}s)")
        return self._token

    def _headers(self) -> dict:
        return {"x-acs-dingtalk-access-token": self._ensure_token(), "Content-Type": "application/json"}

    def upload_attachment(self, file_path: str) -> Optional[str]:
        """上传附件到钉钉存储，返回 file_token"""
        token = self._ensure_token()
        url = f"{self._base_url}/v1.0/storage/upload"
        with open(file_path, "rb") as f:
            resp = httpx.post(
                url,
                headers={"x-acs-dingtalk-access-token": token},
                files={"file": (file_path.split("/")[-1], f)},
                timeout=60,
            )
        if resp.status_code != 200:
            log.error(f"Upload failed: {resp.status_code} {resp.text}")
            return None
        return resp.json().get("data", {}).get("fileToken")

    def insert_record(self, fields: dict[str, Any]) -> Optional[str]:
        """向 AI 表格插入一条记录，返回 record_id"""
        url = f"{self._base_url}/v1.0/iml/batch/insert"
        payload = {
            "baseId": self.base_id,
            "tableId": self.table_id,
            "records": [{"fields": fields}],
        }
        resp = httpx.post(url, headers=self._headers(), json=payload, timeout=30)
        if resp.status_code != 200:
            log.error(f"Insert failed: {resp.status_code} {resp.text[:200]}")
            return None
        data = resp.json()
        return data.get("recordIds", [None])[0]

    def insert_batch(self, items: list[dict[str, Any]], concurrency: int = 5) -> list[Optional[str]]:
        """批量插入"""
        results: list[Optional[str]] = []
        for i in range(0, len(items), concurrency):
            chunk = items[i : i + concurrency]
            url = f"{self._base_url}/v1.0/iml/batch/insert"
            payload = {
                "baseId": self.base_id,
                "tableId": self.table_id,
                "records": [{"fields": it} for it in chunk],
            }
            try:
                resp = httpx.post(url, headers=self._headers(), json=payload, timeout=60)
                if resp.status_code == 200:
                    ids = resp.json().get("recordIds", [])
                    results.extend(ids)
                else:
                    log.error(f"Batch insert failed: {resp.status_code} {resp.text[:200]}")
                    results.extend([None] * len(chunk))
            except Exception as e:
                log.error(f"Batch insert error: {e}")
                results.extend([None] * len(chunk))
            time.sleep(0.5)
        return results


# ============ DWS cli 调用器（首选）============

import subprocess


def run_dws_cli(
    candidates_json: str,
    pdf_dir: str,
    base_id: Optional[str] = None,
    table_id: Optional[str] = None,
    ssh_client=None,
) -> dict:
    """调用云服务器 DWS cli 推送候选人 + PDF 到钉钉

    Returns:
        {"success_count": int, "fail_count": int, "raw_output": str}
    """
    cfg = load_config()
    dws_cfg = cfg.get("dws", {})
    binary = dws_cfg.get("binary_path", "/usr/local/bin/dws")
    template = dws_cfg.get(
        "command_template",
        "dws upload --candidates {json} --pdf-dir {pdf_dir} --base {base} --table {table}",
    )

    base_id = base_id or cfg.get("dingtalk", {}).get("base_id", "")
    table_id = table_id or cfg.get("dingtalk", {}).get("table_id", "")

    cmd = template.format(
        json=candidates_json,
        pdf_dir=pdf_dir,
        base=base_id,
        table=table_id,
    )
    full_cmd = f"{binary} {cmd}" if binary not in cmd else cmd

    if ssh_client:
        # 远端执行
        out, err, rc = ssh_client.run_command(full_cmd)
        log.info(f"DWS cli rc={rc}\nstdout={out[:500]}\nstderr={err[:200]}")
    else:
        # 本地执行
        result = subprocess.run(full_cmd, shell=True, capture_output=True, text=True, timeout=300)
        log.info(f"DWS cli rc={result.returncode}\nstdout={result.stdout[:500]}\nstderr={result.stderr[:200]}")
        out, err, rc = result.stdout, result.stderr, result.returncode

    # 解析输出（约定 DWS cli 输出 JSON 行 {"userid": "...", "record_id": "...", "status": "ok|failed"}）
    record_ids: dict[str, str] = {}
    success = fail = 0
    for line in (out or "").splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            import json as _json
            obj = _json.loads(line)
            uid = obj.get("userid")
            if uid:
                if obj.get("status") == "ok":
                    record_ids[uid] = obj.get("record_id", "")
                    success += 1
                else:
                    fail += 1
        except Exception:
            continue

    return {
        "success_count": success,
        "fail_count": fail,
        "record_ids": record_ids,
        "raw_output": out,
    }


if __name__ == "__main__":
    cfg = load_config()
    if cfg.get("dingtalk", {}).get("app_key"):
        client = DingTalkAIClient()
        token = client._ensure_token()
        print("✅ token ok:", token[:20] + "...")
    else:
        print("DINGTALK_APP_KEY 未配置，跳过")