"""钉钉 Base 只读查询：发现 Base/Table ID、分页读取记录

复用 lib/dingtalk_client.py 的 access token 逻辑。
"""
import json
import sys
from pathlib import Path
from typing import Any, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import httpx

from lib.config_loader import load_config
from lib.logger import setup_logger
from lib.sftp_client import SFTPClient

log = setup_logger()

_BASE_URL = "https://api.dingtalk.com"


class DingTalkBaseReader:
    """钉钉多维表只读查询工具。

    查询 Base 列表、Table 列表、分页读取记录。
    不修改任何钉钉数据。
    """

    def __init__(self):
        cfg = load_config()
        dt = cfg.get("dingtalk", {})
        self.app_key = dt.get("app_key", "")
        self.app_secret = dt.get("app_secret", "")
        self._token: Optional[str] = None
        self._token_expires_at: float = 0
        # 跟踪最近一次查询的错误，用于双失败时抛异常给调用方
        # （避免静默返回空列表让 step1 误以为「读到 0 条记录」）
        self._last_dws_error: Optional[str] = None
        self._last_openapi_error: Optional[str] = None

    # ── token ──

    def _ensure_token(self) -> str:
        import time

        if self._token and time.time() < self._token_expires_at - 60:
            return self._token
        url = f"{_BASE_URL}/v1.0/oauth2/accessToken"
        resp = httpx.post(
            url,
            json={"appKey": self.app_key, "appSecret": self.app_secret},
            timeout=15,
        )
        resp.raise_for_status()
        data = resp.json()
        self._token = data["accessToken"]
        self._token_expires_at = time.time() + data.get("expireIn", 7200)
        return self._token

    def _headers(self) -> dict:
        return {
            "x-acs-dingtalk-access-token": self._ensure_token(),
            "Content-Type": "application/json",
        }

    # ── Base / Table 发现 ──

    def list_bases(self) -> list[dict]:
        """列出所有 Base，返回 [{"baseId": ..., "name": ...}, ...]"""
        url = f"{_BASE_URL}/v1.0/aitable/bases"
        try:
            resp = httpx.get(url, headers=self._headers(), timeout=30)
            if resp.status_code == 200:
                data = resp.json()
                return (data.get("data") or {}).get("items") or data.get("items") or []
            log.warning(f"list_bases http {resp.status_code}: {resp.text[:200]}")
        except Exception as e:
            log.warning(f"list_bases 异常: {e}")
        return []

    def list_tables(self, base_id: str) -> list[dict]:
        """列出指定 Base 下所有 Table，返回 [{"tableId": ..., "name": ...}, ...]"""
        url = f"{_BASE_URL}/v1.0/aitable/bases/{base_id}/tables"
        try:
            resp = httpx.get(url, headers=self._headers(), timeout=30)
            if resp.status_code == 200:
                data = resp.json()
                return (data.get("data") or {}).get("items") or data.get("items") or []
            log.warning(f"list_tables http {resp.status_code}: {resp.text[:200]}")
        except Exception as e:
            log.warning(f"list_tables 异常: {e}")
        return []

    def list_fields(self, base_id: str, table_id: str) -> list[dict]:
        """列出指定 Table 下所有字段，返回 [{"fieldId": ..., "name": ..., "type": ...}, ...]"""
        url = f"{_BASE_URL}/v1.0/aitable/bases/{base_id}/tables/{table_id}/fields"
        try:
            resp = httpx.get(url, headers=self._headers(), timeout=30)
            if resp.status_code == 200:
                data = resp.json()
                return (data.get("data") or {}).get("items") or data.get("items") or []
            log.warning(f"list_fields http {resp.status_code}: {resp.text[:200]}")
        except Exception as e:
            log.warning(f"list_fields 异常: {e}")
        return []

    # ── 记录读取 ──

    def list_records(
        self, base_id: str, table_id: str, page_size: int = 100
    ) -> list[dict]:
        """翻页读取钉钉表所有记录，返回 [{recordId, cells/{fieldId: value}}]

        DWS + OpenAPI 双失败时抛 RuntimeError，让调用方知道是连接问题
        而不是真无数据（避免 step1 误以为「读到 0 条招聘需求」继续跑空）。
        """
        self._last_dws_error = None
        self._last_openapi_error = None
        records = self._list_records_via_dws(base_id, table_id, page_size)
        if records:
            return records
        openapi_records = self._list_records_via_openapi(base_id, table_id, page_size)
        if openapi_records:
            return openapi_records
        # 双失败：抛异常让调用方知道是连接问题
        dws_err = self._last_dws_error or "未知错误"
        openapi_err = self._last_openapi_error or "未知错误"
        raise RuntimeError(
            f"钉钉招聘需求表读取失败（DWS + OpenAPI 双失败）：\n"
            f"  DWS 错误: {dws_err}\n"
            f"  OpenAPI 错误: {openapi_err}\n"
            f"  可能原因：1) 服务器 22 端口被扫描导致 SSH 频繁 reset；"
            f" 2) .env 里 DINGTALK_APP_KEY/APP_SECRET 为空，OpenAPI fallback 不可用"
        )

    def _list_records_via_dws(
        self, base_id: str, table_id: str, page_size: int = 100
    ) -> list[dict]:
        all_records: list[dict] = []
        cursor = ""
        page_no = 0
        dws_cmd_failed = False  # 区分「连接失败」和「连上但 DWS 命令失败」
        try:
            with SFTPClient() as sftp:
                while True:
                    page_no += 1
                    cur_arg = f"--cursor {cursor} " if cursor else ""
                    cmd = (
                        f"dws aitable record query "
                        f"--base-id {base_id} "
                        f"--table-id {table_id} "
                        f"--page-size {page_size} "
                        f"{cur_arg}"
                        f"-f json"
                    )
                    # DWS 命令可能瞬时失败（rc=1，如「组织未开启 CLI 数据访问权限」偶发提示）；
                    # 重试 3 次再放弃，避免单次抖动让整批 step 崩
                    out, err, rc = None, None, None
                    for attempt in range(3):
                        out, err, rc = sftp.run_command(cmd)
                        if rc == 0:
                            break
                        sleep_sec = 2 * (attempt + 1)
                        log.warning(
                            f"DWS record query 失败 page={page_no} attempt={attempt + 1}/3 rc={rc}；{sleep_sec}s 后重试。err={err[:200]}"
                        )
                        if attempt < 2:
                            import time
                            time.sleep(sleep_sec)
                    if rc != 0:
                        log.warning(f"DWS record query 重试 3 次仍失败 page={page_no}: rc={rc} err={err[:300]}")
                        self._last_dws_error = f"DWS 命令失败 rc={rc}: {err[:300]}"
                        dws_cmd_failed = True
                        break
                    try:
                        obj = json.loads(out)
                    except Exception as e:
                        log.warning(f"DWS record query 解析失败 page={page_no}: {e}")
                        self._last_dws_error = f"DWS 输出解析失败: {e}"
                        dws_cmd_failed = True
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
                    log.info(f"  DWS query page={page_no}, fetched={len(records)}, total={len(all_records)}")
                    if not records or not next_cursor:
                        break
                    cursor = next_cursor
                    if page_no > 50:
                        log.warning("DWS record query 分页超过 50 页，安全退出")
                        break
        except Exception as e:
            log.warning(f"DWS record query 异常: {e}")
            self._last_dws_error = f"SFTP/SSH 连接失败: {type(e).__name__}: {str(e)[:300]}"
            return []  # 连接失败，返回空列表（让 list_records 走 OpenAPI fallback）
        # 如果 DWS 命令失败但 SFTP 连上了，也返回空列表让 OpenAPI 兜底
        # 如果 DWS 命令成功但 records 为空（真无数据），_last_dws_error 保持 None
        if dws_cmd_failed:
            return []
        return all_records

    def _list_records_via_openapi(
        self, base_id: str, table_id: str, page_size: int = 100
    ) -> list[dict]:
        all_records: list[dict] = []
        next_token: str = ""

        while True:
            url = (
                f"{_BASE_URL}/v1.0/aitable/bases/{base_id}/tables/{table_id}/records"
                f"?pageSize={page_size}"
            )
            if next_token:
                url += f"&nextToken={next_token}"

            try:
                resp = httpx.get(url, headers=self._headers(), timeout=30)
                if resp.status_code != 200:
                    log.warning(
                        f"list_records http {resp.status_code}: {resp.text[:200]}"
                    )
                    self._last_openapi_error = f"HTTP {resp.status_code}: {resp.text[:200]}"
                    break
                data = resp.json()
                items = (
                    (data.get("data") or {}).get("records")
                    or data.get("records")
                    or []
                )
                for item in items:
                    rid = item.get("recordId") or item.get("id") or ""
                    cells = item.get("fields") or item.get("cells") or {}
                    if rid:
                        all_records.append({"recordId": rid, "cells": cells})

                next_token = (data.get("data") or {}).get("nextToken") or ""
                log.info(
                    f"  OpenAPI query page fetched={len(items)}, total={len(all_records)}"
                )
                if not items or not next_token:
                    break
            except Exception as e:
                log.warning(f"list_records 异常: {e}")
                self._last_openapi_error = f"{type(e).__name__}: {str(e)[:300]}"
                break

        return all_records

    def discover_base_and_table(
        self, base_name: str, table_name: str
    ) -> tuple[str, str]:
        """根据名称查找 Base ID 和 Table ID。

        Returns:
            (base_id, table_id) 找到时。
            找不到则返回 ("", "") 并打印警告日志。
        """
        bases = self.list_bases()
        base_id = ""
        for b in bases:
            if b.get("name", "").strip() == base_name:
                base_id = b.get("baseId", "")
                break

        if not base_id:
            log.warning(
                f"未找到 Base「{base_name}」。可用 Base: {[b.get('name') for b in bases]}"
            )
            return ("", "")

        log.info(f"已发现 Base: {base_name} -> {base_id}")
        tables = self.list_tables(base_id)
        table_id = ""
        for t in tables:
            if t.get("name", "").strip() == table_name:
                table_id = t.get("tableId", "")
                break

        if not table_id:
            log.warning(
                f"未找到 Table「{table_name}」。可用 Table: {[t.get('name') for t in tables]}"
            )
            return (base_id, "")

        log.info(f"已发现 Table: {table_name} -> {table_id}")
        return (base_id, table_id)


def run_discovery(cfg: dict | None = None) -> dict:
    """一次性发现：打印当前钉钉 Base/Table 信息，返回 base_id/table_id

    同时打印候选人发布表和招聘需求表的字段列表，用于维护 fieldId 映射。
    """
    reader = DingTalkBaseReader()
    rr = cfg.get("recruitment_requirements", {}) if cfg else {}
    base_name = rr.get("base_name", "招聘需求系统")
    table_name = rr.get("table_name", "招聘需求填报")

    print(f"\n=== 钉钉 Base 发现 ===")
    bases = reader.list_bases()
    print(f"共 {len(bases)} 个 Base:")
    for b in bases:
        print(f"  {b.get('baseId')}  {b.get('name')}")

    base_id, table_id = reader.discover_base_and_table(base_name, table_name)
    print(f"\n目标 Base: {base_name} -> {base_id}")
    print(f"目标 Table「{table_name}」-> {table_id}")

    if base_id:
        tables = reader.list_tables(base_id)
        print(f"\nBase {base_id} 下的所有 Table:")
        for t in tables:
            print(f"  {t.get('tableId')}  {t.get('name')}")

    if base_id and table_id:
        print(f"\n{table_name} 的字段列表:")
        fields = reader.list_fields(base_id, table_id)
        for f in fields:
            print(f"  {f.get('fieldId')}  {f.get('name')}  [{f.get('type')}]")

    print(f"\n=== 发现结果 ===")
    result = {"base_id": base_id, "table_id": table_id}
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return result


if __name__ == "__main__":
    run_discovery()