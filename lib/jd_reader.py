"""JD Excel 读取器：统一解析岗位信息、关键词、51job 岗位名、跳过标记等"""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import openpyxl

from lib.logger import setup_logger

log = setup_logger()


SKIP_INDICATORS = ["暂时没有发", "没有发", "暂不", "先不"]


def parse_keywords(cell) -> list[str]:
    if not cell or not isinstance(cell, str):
        return []
    return [k.strip() for k in cell.replace("、", " ").replace(",", " ").replace("/", " ").split() if k.strip()]


def load_jd_positions(excel_path: str, sheet_name: str = "Sheet1") -> list[dict]:
    """读 JD Excel，返回 [{position, keywords, position_51job, skip}, ...]

    支持自动定位表头列（兼容新旧格式）：
    - 招聘岗位 → position（内部名称）
    - 前程无忧发布职位名称 → position_51job（51job 上的岗位名）
    - 搜索简历关键词 → keywords
    - 备注 → 内含"储备"标记的 skip=True

    如果"前程无忧发布职位名称"列未找到，position_51job 回退到 position。
    如果某行"前程无忧发布职位名称"包含"没有发"或"暂时"等占位词 → skip=True。
    """
    wb = openpyxl.load_workbook(excel_path, data_only=True)
    ws = wb[sheet_name] if sheet_name in wb.sheetnames else wb.active
    rows = list(ws.iter_rows(values_only=True))
    log.info(f"JD Excel 读入 {len(rows)} 行（表: {ws.title}）")

    # 自动定位表头列
    pos_col = kw_col = job51_col = note_col = None
    header_idx = -1
    for i, r in enumerate(rows[:6]):
        if not r:
            continue
        for j, cell in enumerate(r):
            if not isinstance(cell, str):
                continue
            txt = cell.replace("\n", "").strip()
            if txt == "招聘岗位":
                pos_col = j
                header_idx = i
            if "搜索" in txt and "关键词" in txt:
                kw_col = j
            if "前程无忧" in txt and "职位" in txt:
                job51_col = j
            if txt == "备注":
                note_col = j
        if pos_col is not None and kw_col is not None:
            break

    # 兜底
    if pos_col is None:
        pos_col, kw_col = 3, 6
        job51_col = 4  # 根据当前 Excel 结构：col E(4) = 前程无忧发布职位名称
        note_col = 9   # col J(9) = 备注
        header_idx = 2
        log.warning(f"未识别到完整表头，使用兜底 pos_col={pos_col} kw_col={kw_col} job51_col={job51_col} note_col={note_col}")
    else:
        log.info(f"表头定位：row={header_idx} pos_col={pos_col} kw_col={kw_col} job51_col={job51_col} note_col={note_col}")

    positions = []
    for r in rows[header_idx + 1:]:
        if not r or len(r) <= max(pos_col, kw_col):
            continue
        raw_pos = r[pos_col]
        if not raw_pos:
            continue

        position = str(raw_pos).replace("\n", "").replace("\r", "").strip()

        # 前程无忧发布职位名称
        position_51job = position  # 默认回退
        if job51_col is not None and len(r) > job51_col and r[job51_col]:
            raw_51 = str(r[job51_col]).replace("\n", "").replace("\r", "").strip()
            if raw_51:
                position_51job = raw_51

        # 跳过检测
        skip = False
        if any(ind in position_51job for ind in SKIP_INDICATORS):
            skip = True
            log.info(f"  ⏭️  [{position}] 前程无忧名称包含跳过标记: {position_51job}")
        if note_col is not None and len(r) > note_col and r[note_col]:
            note = str(r[note_col]).replace("\n", "").strip()
            if "储备" in note and skip:
                log.info(f"  ⏭️  [{position}] 备注标记为储备 + 跳过")

        # 关键词
        keywords_raw = r[kw_col] if kw_col is not None and len(r) > kw_col and r[kw_col] else ""
        if isinstance(keywords_raw, str):
            keywords = parse_keywords(keywords_raw)
        else:
            keywords = []

        if position == "合计":
            continue
        positions.append({
            "position": position,
            "keywords": keywords,
            "position_51job": position_51job,
            "skip": skip,
        })

    active = [p for p in positions if not p["skip"]]
    skipped = [p for p in positions if p["skip"]]
    log.info(f"解析到 {len(positions)} 个岗位（活跃 {len(active)}，跳过 {len(skipped)}）: "
             f"活跃={[p['position'] for p in active]} 跳过={[p['position'] for p in skipped]}")
    return positions