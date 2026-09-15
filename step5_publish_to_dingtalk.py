"""Step 5: 写 MySQL 终态 + 通过 DWS cli 推送到钉钉 AI 多维表

流程：
  1. 阶段 A: UPDATE candidates SET resume_remote_path
  2. 阶段 B: 在云服务器上批量
       a) dws aitable attachment upload --base-id ... --file-name ... --size ... --mime-type application/pdf
          → 拿到 uploadUrl + fileToken
       b) curl -X PUT -T <pdf> "<uploadUrl>" -H "Content-Type: application/pdf"
          → OSS HTTP 200
       c) 累积成 records JSON：[{"cells": {"<fieldId>": <value>, ..., "<attachmentField>": [{"fileToken": "..."}]}}]
  3. 阶段 C: dws aitable record create --base-id ... --table-id ... --records-file /tmp/records.json
       → 拿 recordIds
  4. 阶段 D: UPDATE candidates SET dingtalk_record_id, dingtalk_status=1
"""
import argparse
import json
import re
import sys
import time
from datetime import date
from pathlib import Path

from lib.config_loader import load_config
from lib.db import update_dingtalk_status, update_remote_path
from lib.logger import setup_logger
from lib.sftp_client import SFTPClient

log = setup_logger()


# 钉钉表 fieldId 映射（从 dws aitable field list 获取）
FIELD_IDS = {
    "userid": "i8TlLka",          # 用户ID (text)
    "job_position": "ZUFQDFL",    # 岗位名称 (text)
    "name": "f8YfxcD",            # 姓名 (text)
    "sex": "066Tm0D",             # 性别 (singleSelect: 男/女)
    "age": "K6FOdcW",             # 年龄 (number)
    "education": "j2GL1Pp",       # 学历 (text)
    "school": "0B93ruZ",          # 学校 (text)
    "major": "dBXBFgg",           # 专业 (text)
    "work_years": "IZrF6Mv",      # 工作年限 (text)
    "recent_company": "U3Asz9a",  # 最近公司 (text)
    "recent_position": "ZE9hxyX", # 最近职位 (text)
    "expect_salary": "MzzSn9Y",   # 期望薪资 (text)
    "expect_area": "86M8nMk",     # 期望地区 (text)
    "distance": "27BBwQC",        # 距离 (text)
    "industry_tags": "hMyUhJS",   # 行业标签 (text)
    "selected_tags": "a75pZcl",   # 精选标签 (text)
    "advantage": "tWdJYYM",       # 个人优势 (text) -> ai_comment
    "resume_slicing": "LNl3eRl",  # 简历切片 (text)
    "total_score": "jxGiXwv",     # 综合评分 (number)
    "score_work_exp": "ZTt7MUy",  # 经验评分 (number)
    "score_edu": "3KYGbzP",       # 学历评分 (number)
    "score_skills": "u6DAoYr",    # 技能评分 (number)
    "score_salary": "OOO67uc",    # 薪资评分 (number)
    "score_distance": "HBy7ZCi",  # 距离评分 (number)
    "score_qualification_match": "Y1n9Ej9",  # 任职资格匹配分 (number)
    "score_experience_match": "IZJePE6",     # 经验匹配分 (number)
    "score_skill_match": "nO0eSOc",          # 技能匹配分 (number)
    "score_stability_risk": "QX3uWwA",       # 稳定性/风险分 (number)
    "score_communication_priority": "bwaS40c", # 沟通优先级分 (number)
    "added_at": "AaTlUKL",        # 入库时间 (date)
    "upload_date": "2AMnc9H",     # 上传日期 (date)
    "attachment": "4c55mPo",      # 简历 (attachment)
}


def apply_field_id_overrides(cfg: dict) -> None:
    for key, field_id in cfg.get("ai_scoring", {}).get("dingtalk_field_ids", {}).items():
        if key in FIELD_IDS and field_id:
            FIELD_IDS[key] = field_id


def _sanitize(text: str) -> str:
    """清除钉钉 API 认为「危险」的 Unicode 字符

    DingTalk record create 会拒绝包含某些控制字符/零宽字符的数据。
    清理范围：
    - C0 控制字符 (U+0000-U+001F) 保留 \t \n \r
    - C1 控制字符 (U+007F-U+009F)
    - 零宽字符 (U+200B-U+200F, U+2028-U+202F, U+2060-U+2064)
    - 替代区 (U+D800-U+DFFF)
    - 特殊/不可见字符
    """
    if not isinstance(text, str):
        return text
    # 1) 裸露的 surrogate（常见于垃圾编码数据）
    text = re.sub(r"[\ud800-\udfff]", "", text)
    # 2) 控制字符（保留 tab / lf / cr）
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]", "", text)
    # 3) 零宽 + 特殊不可见
    text = re.sub(r"[​-‏ - ⁠-⁤﻿]", "", text)
    return text.strip()


def build_cells(c: dict, file_token: str | None) -> dict:
    """把候选人字典映射为 dws record cells"""
    cells = {}

    def put(key, value):
        if value is None or value == "":
            return
        if isinstance(value, str):
            value = _sanitize(value)
        fid = FIELD_IDS.get(key)
        if not fid:
            return
        cells[fid] = value

    put("userid", str(c.get("userid", "")))
    put("job_position", c.get("job_position", ""))
    put("name", c.get("name", ""))
    sex = c.get("sex")
    if sex in ("男", "女"):
        put("sex", sex)
    put("age", c.get("age"))
    put("education", c.get("education") or c.get("degree"))
    put("school", c.get("school"))
    put("major", c.get("major"))
    # work_years=0 是有效值（应届生），不能用 or 链（0 会被当 falsy 跳过）
    yrs = c.get("work_years")
    if yrs is None:
        yrs = c.get("years")
    if yrs is not None:
        put("work_years", f"{yrs}年")
    put("recent_company", c.get("recent_company"))
    put("recent_position", c.get("recent_position"))
    put("expect_salary", c.get("expect_salary"))
    put("expect_area", c.get("expect_area"))
    dist = c.get("distance") or c.get("distance_km")
    if dist is not None:
        put("distance", f"{dist}km")
    # 行业标签（text）
    industry = c.get("industry_tags") or c.get("industry") or ""
    if industry:
        put("industry_tags", industry)
    # 精选标签：text 字段，把 list 拼成 / 分隔
    sel = c.get("selected_tags") or []
    if isinstance(sel, list) and sel:
        put("selected_tags", " / ".join(str(x) for x in sel if x))
    elif isinstance(sel, str) and sel:
        put("selected_tags", sel)
    # 简历切片
    slicing = c.get("resume_slicing") or ""
    if slicing:
        put("resume_slicing", _sanitize(slicing[:5000]))  # text 字段保护
    put("advantage", _sanitize(c.get("ai_comment", "") or c.get("highlight", "")))
    put("total_score", c.get("total_score"))
    put("score_work_exp", c.get("score_work_exp"))
    put("score_edu", c.get("score_edu"))
    put("score_skills", c.get("score_skills"))
    put("score_salary", c.get("score_salary"))
    put("score_distance", c.get("score_distance"))
    put("score_qualification_match", c.get("score_qualification_match"))
    put("score_experience_match", c.get("score_experience_match"))
    put("score_skill_match", c.get("score_skill_match"))
    put("score_stability_risk", c.get("score_stability_risk"))
    put("score_communication_priority", c.get("score_communication_priority"))
    # 入库时间：当前日期，钉钉 date 字段 formatter=YYYY-MM-DD，必须用字符串
    today_str = time.strftime("%Y-%m-%d", time.localtime())
    cells[FIELD_IDS["added_at"]] = today_str
    cells[FIELD_IDS["upload_date"]] = today_str

    if file_token:
        cells[FIELD_IDS["attachment"]] = [{"fileToken": file_token}]

    return cells


def upload_attachment_remote(sftp: SFTPClient, base_id: str, remote_pdf: str) -> str | None:
    """在云服务器上完成 3 步附件上传，返回 fileToken。"""
    file_name = remote_pdf.rsplit("/", 1)[-1]

    # 步骤 1：拿 size
    out, err, rc = sftp.run_command(f"stat -c %s {remote_pdf}")
    if rc != 0:
        log.error(f"stat 失败 {remote_pdf}: {err}")
        return None
    size = int(out.strip())

    # 步骤 2：dws aitable attachment upload 拿 uploadUrl + fileToken
    cmd = (
        f"dws aitable attachment upload "
        f"--base-id {base_id} "
        f"--file-name {file_name} "
        f"--size {size} "
        f"--mime-type application/pdf "
        f"-f json"
    )
    out, err, rc = sftp.run_command(cmd)
    if rc != 0:
        log.error(f"prepare upload 失败 {file_name}: rc={rc} err={err[:200]}")
        return None
    try:
        obj = json.loads(out)
    except Exception as e:
        log.error(f"解析 prepare 输出失败 {file_name}: {e}; raw={out[:300]}")
        return None
    data = obj.get("data") or {}
    upload_url = data.get("uploadUrl")
    file_token = data.get("fileToken")
    if not upload_url or not file_token:
        log.error(f"prepare 缺字段 {file_name}: {obj}")
        return None

    # 步骤 3：curl PUT 文件到 OSS（必须 Content-Type: application/pdf 才匹配签名）
    # uploadUrl 含特殊字符，必须双引号包裹
    put_cmd = (
        f"curl -X PUT -T {remote_pdf} \"{upload_url}\" "
        f"-H \"Content-Type: application/pdf\" "
        f"-w \"HTTP:%{{http_code}}\\n\" -s -o /tmp/oss_resp.txt"
    )
    out, err, rc = sftp.run_command(put_cmd)
    if rc != 0 or "HTTP:200" not in out:
        log.error(f"OSS PUT 失败 {file_name}: rc={rc} out={out[:200]} err={err[:200]}")
        return None

    return file_token


def clear_dingtalk_table(sftp: SFTPClient, base_id: str, table_id: str) -> int:
    """阶段 0：清空钉钉表中所有历史记录。返回删除条数。"""
    log.info("阶段 0: 清空钉钉表历史记录")
    all_ids: list[str] = []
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
            log.error(f"record query 失败 page={page_no}: rc={rc} err={err[:300]}")
            break
        try:
            obj = json.loads(out)
        except Exception as e:
            log.error(f"解析 record query 输出失败 page={page_no}: {e} raw={out[:500]}")
            break
        data = obj.get("data") or {}
        records = data.get("records") or data.get("items") or []
        if isinstance(data, list):
            records = data
        for r in records:
            rid = r.get("recordId") or r.get("id") or r.get("record_id")
            if rid:
                all_ids.append(rid)
        next_cursor = data.get("nextCursor") or data.get("nextToken") or data.get("pageToken") or ""
        log.info(f"  query page={page_no}, fetched={len(records)}, total={len(all_ids)}, next={next_cursor[:8]}")
        if not records or not next_cursor:
            break
        cursor = next_cursor
        if page_no > 100:
            log.warning("分页超过 100 页，安全退出")
            break
    if not all_ids:
        log.info("钉钉表为空，无需清理")
        return 0

    log.info(f"准备删除 {len(all_ids)} 条历史记录")
    BATCH = 100  # dws cli 上限就是 100
    deleted = 0
    for start in range(0, len(all_ids), BATCH):
        chunk = all_ids[start : start + BATCH]
        ids_arg = ",".join(chunk)
        cmd = (
            f"dws aitable record delete "
            f"--base-id {base_id} "
            f"--table-id {table_id} "
            f"--record-ids {ids_arg} "
            f"--yes "  # 必须加，否则会卡在交互确认
            f"-f json"
        )
        out, err, rc = sftp.run_command(cmd)
        if rc != 0:
            log.error(f"record delete 失败 chunk={start}: rc={rc} err={err[:300]}")
            continue
        deleted += len(chunk)
        log.info(f"  delete chunk start={start}, deleted={deleted}/{len(all_ids)}")
    log.info(f"✅ 阶段 0: 已清空 {deleted}/{len(all_ids)} 条历史记录")
    return deleted


def clear_drive_resume_pdfs(sftp: SFTPClient) -> int:
    """阶段 0.5：清理钉钉个人云盘（mySpace, "我的存储管理"）下的简历 PDF。

    简历命名格式：纯数字 userid + .pdf（例如 802799856.pdf）。
    流程：
      1. dws drive list-spaces --space-type mySpace 拿 spaceId / rootFolderId
      2. dws drive list 翻页拿 fileId 列表（按 createTime desc 排序，最大 limit=50）
      3. 用正则筛 \\d+\\.pdf 命名的文件
      4. 分批删除（每批 30 条），dws drive delete --node <fileId> --yes
    """
    log.info("阶段 0.5: 清理钉钉个人云盘历史简历 PDF")
    # 1) 拿 mySpace
    out, err, rc = sftp.run_command("dws drive list-spaces --space-type mySpace -f json")
    if rc != 0:
        log.error(f"list-spaces mySpace 失败: rc={rc} err={err[:200]}")
        return 0
    try:
        sp_obj = json.loads(out)
    except Exception as e:
        log.error(f"解析 list-spaces 输出失败: {e} raw={out[:300]}")
        return 0
    sp_items = (sp_obj.get("result") or {}).get("items") or []
    if not sp_items:
        log.info("未发现 mySpace，跳过云盘清理")
        return 0
    space_id = sp_items[0].get("spaceId")
    root_folder = sp_items[0].get("rootFolderId")
    log.info(f"  mySpace: spaceId={space_id} root={root_folder}")

    # 2) 翻页拿全部文件
    import re
    PDF_RE = re.compile(r"^\d+\.pdf$", re.IGNORECASE)
    targets: list[dict] = []  # [{fileId, name, createTime}]
    cursor = ""
    page_no = 0
    while True:
        page_no += 1
        ca = f"--cursor {cursor} " if cursor else ""
        cmd = (
            f"dws drive list "
            f"--space-id {space_id} "
            f"--folder {root_folder} "
            f"--limit 50 "
            f"--order-by createTime --order desc "
            f"{ca}-f json"
        )
        out, err, rc = sftp.run_command(cmd)
        if rc != 0:
            log.error(f"drive list 失败 page={page_no}: rc={rc} err={err[:200]}")
            break
        try:
            obj = json.loads(out)
        except Exception as e:
            log.error(f"解析 drive list 输出失败 page={page_no}: {e}")
            break
        result = obj.get("result") or {}
        items = result.get("items") or []
        for it in items:
            name = it.get("name") or ""
            if it.get("type") == "FILE" and PDF_RE.match(name):
                targets.append({
                    "fileId": it.get("fileId"),
                    "name": name,
                    "createTime": it.get("createTime"),
                })
        next_cursor = result.get("nextCursor") or ""
        log.info(f"  drive list page={page_no}, fetched={len(items)}, matched_pdf_total={len(targets)}, next={(next_cursor or '')[:8]}")
        if not items or not next_cursor:
            break
        cursor = next_cursor
        if page_no > 200:
            log.warning("drive list 分页超过 200 页，安全退出")
            break

    if not targets:
        log.info("个人云盘无简历 PDF 需清理")
        return 0

    # 3) 分批删除（每批 30 条，文档建议）
    log.info(f"准备删除 {len(targets)} 个简历 PDF（送回收站）")
    BATCH = 30
    deleted = 0
    fail = 0
    for start in range(0, len(targets), BATCH):
        chunk = targets[start : start + BATCH]
        for t in chunk:
            cmd = f"dws drive delete --node {t['fileId']} --yes -f json"
            out, err, rc = sftp.run_command(cmd)
            if rc != 0:
                fail += 1
                log.warning(f"  drive delete 失败 {t['name']}: rc={rc} err={err[:150]}")
                continue
            deleted += 1
        log.info(f"  drive delete batch start={start}, deleted={deleted}/{len(targets)}, fail={fail}")
    log.info(f"✅ 阶段 0.5: 已删除 {deleted}/{len(targets)} 个简历 PDF（失败 {fail}）")
    return deleted


def main():
    parser = argparse.ArgumentParser(description="Step 5: 写库 + 推钉钉")
    parser.add_argument("--date", help="pipeline 日期目录（默认今天）")
    parser.add_argument("--limit", type=int, default=0, help="只推前 N 条（调试用，0=全量）")
    parser.add_argument("--skip-attachment", action="store_true", help="跳过附件上传，仅推文本字段")
    parser.add_argument("--force-clear", action="store_true", help="强制清空钉钉表（默认不清空，直接追加）")
    parser.add_argument("--skip-drive-clear", action="store_true", help="跳过清理个人云盘历史简历 PDF（默认会清理）")
    args = parser.parse_args()

    cfg = load_config()
    apply_field_id_overrides(cfg)
    output_root = Path(cfg.get("pipeline", {}).get("output_root", r"D:\简历信息\pipeline"))
    output_dir = output_root / (args.date or str(date.today()))

    step2 = output_dir / "step2_scored.json"
    step4 = output_dir / "step4_upload_index.json"
    if not step2.exists() or not step4.exists():
        log.error(f"缺失依赖：step2={step2.exists()} step4={step4.exists()}")
        sys.exit(1)

    base_id = cfg.get("dingtalk", {}).get("base_id", "")
    table_id = cfg.get("dingtalk", {}).get("table_id", "")
    if not base_id or not table_id:
        log.error("配置缺失 dingtalk.base_id / table_id")
        sys.exit(1)

    with open(step2, "r", encoding="utf-8") as f:
        scored = json.load(f)
    with open(step4, "r", encoding="utf-8") as f:
        uploaded = json.load(f)

    remote_paths: dict[str, str] = uploaded.get("remote_paths", {})

    # 收集候选人（按岗位扁平化，跨岗位 userid 去重，保留首次）
    candidates: list[dict] = []
    seen = set()
    for pos, lst in scored.items():
        for c in lst:
            uid = str(c.get("userid", ""))
            if not uid or uid in seen:
                continue
            if uid not in remote_paths:
                log.warning(f"跳过无 PDF 的候选人 {uid} ({c.get('name')})")
                continue
            c["job_position"] = pos
            candidates.append(c)
            seen.add(uid)

    if args.limit > 0:
        candidates = candidates[: args.limit]
    log.info(f"准备推送 {len(candidates)} 条候选人到钉钉表 {table_id}")

    # 输入核验：钉钉表关键字段（避免脏数据上传后再清理）
    # 注意：work_years=0 是有效值（应届生/刚毕业），不算缺失——与 step1/step2 保持一致
    def _is_empty(v) -> bool:
        if v is None:
            return True
        if isinstance(v, str) and not v.strip():
            return True
        if isinstance(v, (list, dict)) and not v:
            return True
        return False

    OUT_CHECKS = {"name": 0.05, "userid": 0.05, "recent_position": 0.30, "work_years": 0.30}
    fail_msgs = []
    if candidates:
        n = len(candidates)
        for f, th in OUT_CHECKS.items():
            miss = sum(1 for c in candidates if _is_empty(c.get(f)))
            if miss / n > th:
                fail_msgs.append(f"{f}缺{miss}/{n}({miss/n:.0%})>阈值{th:.0%}")
    if fail_msgs:
        log.error("❌ step5 输入核验未通过：" + "; ".join(fail_msgs))
        log.error("   step2 数据存在系统性字段缺失，禁止推送钉钉")
        sys.exit(2)
    log.info("✅ step5 输入核验通过")

    # ============ 阶段 0：清空钉钉表历史记录（默认跳过，追加模式）============
    if args.force_clear:
        try:
            with SFTPClient() as sftp_clear:
                clear_dingtalk_table(sftp_clear, base_id, table_id)
        except Exception as e:
            log.error(f"清空钉钉表失败（继续执行后续阶段）: {e}")
    else:
        log.info("跳过阶段 0（默认追加模式，不清理历史记录）")

    # ============ 阶段 0.5：清理个人云盘历史简历 PDF ============
    if not args.skip_drive_clear:
        try:
            with SFTPClient() as sftp_drive:
                clear_drive_resume_pdfs(sftp_drive)
        except Exception as e:
            log.error(f"清理云盘历史 PDF 失败（继续执行后续阶段）: {e}")
    else:
        log.info("跳过阶段 0.5（--skip-drive-clear）")

    # ============ 阶段 A：UPDATE resume_remote_path ============
    log.info("阶段 A: 更新 MySQL resume_remote_path")
    a_ok = 0
    for c in candidates:
        uid = str(c["userid"])
        try:
            update_remote_path(uid, remote_paths[uid])
            a_ok += 1
        except Exception as e:
            log.warning(f"update_remote_path 失败 {uid}: {e}")
    log.info(f"✅ 已更新 {a_ok}/{len(candidates)} 条 resume_remote_path")

    # ============ 阶段 B+C：附件上传 + 拼装 records 推送 ============
    record_ids: dict[str, str] = {}
    success = fail = 0

    with SFTPClient() as sftp:
        records: list[dict] = []
        userid_order: list[str] = []  # 与 records 一一对应，方便回填

        log.info("阶段 B: 上传附件到 OSS（每条 3 步）")
        for i, c in enumerate(candidates, 1):
            uid = str(c["userid"])
            remote_pdf = remote_paths[uid]
            ft = None
            if not args.skip_attachment:
                ft = upload_attachment_remote(sftp, base_id, remote_pdf)
                if not ft:
                    log.warning(f"[{i}/{len(candidates)}] 附件上传失败 {uid} ({c.get('name')})")
            cells = build_cells(c, ft)
            records.append({"cells": cells})
            userid_order.append(uid)
            if i % 10 == 0:
                log.info(f"  附件上传进度 {i}/{len(candidates)}")

        log.info(f"✅ 阶段 B 完成，准备 records JSON 共 {len(records)} 条")

        # 写到云服务器临时文件
        records_remote = "/tmp/dingtalk_records.json"
        records_json = json.dumps(records, ensure_ascii=False)
        # 通过 stdin/echo 写入太长，改用 SFTP put
        local_tmp = output_dir / "records_for_dws.json"
        with open(local_tmp, "w", encoding="utf-8") as f:
            f.write(records_json)
        sftp._sftp.put(str(local_tmp), records_remote)
        log.info(f"✅ records JSON 已上传到 {records_remote}")

        # ============ 阶段 C: dws aitable record create ============
        # 钉钉一次最多 100 条；分批
        BATCH = 50
        all_record_ids: list[str] = []
        for start in range(0, len(records), BATCH):
            chunk = records[start : start + BATCH]
            chunk_remote = f"/tmp/dingtalk_records_chunk_{start}.json"
            chunk_local = output_dir / f"records_chunk_{start}.json"
            with open(chunk_local, "w", encoding="utf-8") as f:
                f.write(json.dumps(chunk, ensure_ascii=False))
            sftp._sftp.put(str(chunk_local), chunk_remote)

            cmd = (
                f"dws aitable record create "
                f"--base-id {base_id} "
                f"--table-id {table_id} "
                f"--records-file {chunk_remote} "
                f"-f json"
            )
            out, err, rc = sftp.run_command(cmd)
            if rc != 0:
                log.error(f"record create 失败 chunk={start}: rc={rc} err={err[:300]} out={out[:500]}")
                continue
            try:
                obj = json.loads(out)
            except Exception as e:
                log.error(f"解析 record create 输出失败: {e} raw={out[:500]}")
                continue
            data = obj.get("data") or {}
            ids = (
                data.get("newRecordIds")
                or data.get("recordIds")
                or data.get("ids")
                or []
            )
            if not ids and isinstance(data, list):
                ids = [r.get("id") for r in data if isinstance(r, dict)]
            log.info(f"  chunk start={start} 写入 {len(ids)}/{len(chunk)} 条")
            all_record_ids.extend(ids)

        log.info(f"✅ 阶段 C: 钉钉 record create 共返回 {len(all_record_ids)} 条 recordId")

        # 回填映射
        for idx, rid in enumerate(all_record_ids):
            if idx < len(userid_order):
                record_ids[userid_order[idx]] = rid
                success += 1
        fail = len(candidates) - success

    # ============ 阶段 D：回写 dingtalk_status ============
    log.info("阶段 D: 回写 MySQL dingtalk_status")
    status_ok = 0
    for uid, rid in record_ids.items():
        try:
            update_dingtalk_status(uid, rid, 1)
            status_ok += 1
        except Exception as e:
            log.warning(f"update_dingtalk_status 失败 {uid}: {e}")
    # 失败的标 2
    for c in candidates:
        uid = str(c["userid"])
        if uid not in record_ids:
            try:
                update_dingtalk_status(uid, "", 2)
            except Exception:
                pass
    log.info(f"✅ 阶段 D: dingtalk_status 已回写 {status_ok} 条")

    # ============ summary ============
    summary = {
        "date": args.date or str(date.today()),
        "total": len(candidates),
        "success": success,
        "fail": fail,
        "mysql_remote_path_updated": a_ok,
        "mysql_status_updated": status_ok,
        "by_position": {pos: sum(1 for c in scored[pos] if str(c.get("userid")) in record_ids) for pos in scored.keys()},
    }
    out_file = output_dir / "summary.json"
    with open(out_file, "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)
    log.info(f"✅ 写入 {out_file}\n{json.dumps(summary, ensure_ascii=False, indent=2)}")


if __name__ == "__main__":
    main()
