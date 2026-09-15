"""统一招聘需求加载器：从钉钉 Base 读取招聘中岗位

替换原来的 JD Excel 读取方式。
返回的字段结构与 load_jd_positions() 兼容：
    {position, keywords, position_51job, headcount, qualification, remark, status, skip}
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from lib.dingtalk_base_reader import DingTalkBaseReader
from lib.jd_reader import parse_keywords
from lib.logger import setup_logger

log = setup_logger()

SKIP_INDICATORS = ["暂时没有发", "没有发", "暂不", "先不"]


def _field_name_to_id_mapping(fields: list[dict]) -> dict[str, str]:
    """将钉钉字段列表转换为 {字段名: fieldId}"""
    return {f.get("name") or f.get("fieldName", ""): f.get("fieldId", "") for f in fields}


def _cell_value(value):
    if isinstance(value, dict):
        return value.get("name") or value.get("value") or value.get("text") or ""
    if isinstance(value, list):
        return ",".join(str(_cell_value(v)) for v in value if _cell_value(v))
    return value


def load_recruitment_positions(cfg: dict) -> list[dict]:
    """从钉钉 Base「招聘需求系统 / 招聘需求填报」读取招聘中岗位

    返回 [{position, keywords, position_51job, headcount, qualification, remark, status, skip}, ...]

    cfg 要求含 recruitment_requirements 段：
        base_id: ...
        table_id: ...
        active_status: 招聘中
        fields:
          position: 招聘岗位
          position_51job: 前程无忧发布职位名称
          headcount: 需求人数
          qualification: 任职资格
          keywords: 搜索简历关键词
          remark: 备注
          status: 岗位状态
    """
    rr = cfg.get("recruitment_requirements", {})
    base_id = rr.get("base_id", "")
    table_id = rr.get("table_id", "")
    active_status = rr.get("active_status", "招聘中")
    field_map = rr.get("fields", {})

    if not base_id or not table_id:
        log.error("配置缺失 recruitment_requirements.base_id / table_id，"
                   "请先运行 lib/dingtalk_base_reader.py run_discovery() 查询")
        return []

    # 字段中文名 -> 业务 key
    field_keys = {
        field_map.get("position", "招聘岗位"): "position",
        field_map.get("position_51job", "前程无忧发布职位名称"): "position_51job",
        field_map.get("headcount", "需求人数"): "headcount",
        field_map.get("qualification", "任职资格"): "qualification",
        field_map.get("keywords", "搜索简历关键词"): "keywords",
        field_map.get("remark", "备注"): "remark",
        field_map.get("status", "岗位状态"): "status",
    }

    reader = DingTalkBaseReader()

    # 优先使用已固化 fieldId，避免运行时依赖中文字段名发现。
    key_to_field_id: dict[str, str] = dict(rr.get("field_ids", {}) or {})
    if not key_to_field_id:
        fields = reader.list_fields(base_id, table_id)
        name_to_id = _field_name_to_id_mapping(fields)
        for cn_name, biz_key in field_keys.items():
            fid = name_to_id.get(cn_name)
            if fid:
                key_to_field_id[biz_key] = fid
            else:
                log.warning(f"钉钉表缺少字段「{cn_name}」（业务 key={biz_key}），将跳过该字段")

    # 读取所有记录
    records = reader.list_records(base_id, table_id)
    log.info(f"从钉钉招聘需求表读取到 {len(records)} 条记录")

    if not records:
        log.warning("钉钉招聘需求表无记录")
        return []

    positions = []
    for rec in records:
        cells = rec.get("cells", {})
        record_id = rec.get("recordId", "")

        # 岗位状态
        status_fid = key_to_field_id.get("status", "")
        raw_status = _cell_value(cells.get(status_fid, "")) if status_fid else ""
        raw_status = str(raw_status).strip()

        # 只保留招聘中的岗位
        if raw_status != active_status:
            continue

        # 招聘岗位
        pos_fid = key_to_field_id.get("position", "")
        position = ""
        if pos_fid:
            raw_pos = _cell_value(cells.get(pos_fid, ""))
            position = str(raw_pos).strip()
        if not position:
            continue

        # 前程无忧发布职位名称
        p51_fid = key_to_field_id.get("position_51job", "")
        position_51job = position  # 默认回退
        if p51_fid:
            raw_p51 = _cell_value(cells.get(p51_fid, ""))
            if raw_p51:
                position_51job = str(raw_p51).strip()

        # 需求人数（整数化）
        hc_fid = key_to_field_id.get("headcount", "")
        headcount = 1
        if hc_fid:
            raw_hc = _cell_value(cells.get(hc_fid, ""))
            try:
                headcount = max(1, int(float(str(raw_hc))))
            except (ValueError, TypeError):
                headcount = 1

        # 任职资格
        qual_fid = key_to_field_id.get("qualification", "")
        qualification = ""
        if qual_fid:
            raw_qual = _cell_value(cells.get(qual_fid, ""))
            if raw_qual:
                qualification = str(raw_qual).strip()

        # 搜索简历关键词
        kw_fid = key_to_field_id.get("keywords", "")
        keywords = []
        if kw_fid:
            raw_kw = _cell_value(cells.get(kw_fid, ""))
            if raw_kw:
                keywords = parse_keywords(raw_kw)

        # 备注
        remark_fid = key_to_field_id.get("remark", "")
        remark = ""
        if remark_fid:
            raw_remark = _cell_value(cells.get(remark_fid, ""))
            if raw_remark:
                remark = str(raw_remark).strip()

        # 跳过检测
        skip = False
        if any(ind in position_51job for ind in SKIP_INDICATORS):
            skip = True
            log.info(f"  ⏭️  [{position}] 前程无忧名称包含跳过标记: {position_51job}")

        positions.append({
            "position": position,
            "position_51job": position_51job,
            "headcount": headcount,
            "qualification": qualification,
            "keywords": keywords,
            "remark": remark,
            "status": raw_status,
            "skip": skip,
        })

    active = [p for p in positions if not p["skip"]]
    skipped = [p for p in positions if p["skip"]]
    log.info(
        f"钉钉招聘需求：解析到 {len(positions)} 个（活跃 {len(active)}，跳过 {len(skipped)}）: "
        f"活跃={[p['position'] for p in active]} 跳过={[p['position'] for p in skipped]}"
    )
    return positions