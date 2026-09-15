"""AI 批量多维评分：按岗位任职资格批量评估候选人

模型输出总分和 5 个维度分；结果按候选人 userid 回填。
"""
import asyncio
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from lib.llm_client import chat
from lib.logger import setup_logger

log = setup_logger()

SCORE_FIELDS = [
    "total_score",
    "score_qualification_match",
    "score_experience_match",
    "score_skill_match",
    "score_stability_risk",
    "score_communication_priority",
]


# 公司画像：让 AI 知道要为怎样一家公司筛人。诚实写优劣势，让 LLM 评估反向匹配。
# 使用时请按本公司实际情况改写（行业、规模、作息、薪资水平等）。
COMPANY_PROFILE = """【公司画像】评分须同时判断「我们看上候选人」和「候选人会不会接受我们」两个方向。
- 基本面：中小型企业，扁平化管理，处于业务扩张期，节奏快、一人多岗、成长空间大。
- 公司劣势（必须纳入反向匹配）：薪资在市场中处于中等偏下水平；作息/福利资源不如大厂；缺少体系化培训。
- 倾向人才：看重成长空间、能接受多任务、有相关行业经验或学习意愿强。
- 不倾向人才（反向匹配扣分）：期望薪资远超 budget 且无协商空间；对作息/福利有硬性要求而公司无法满足；追求大厂资源平台；overqualified（年限远超岗位）；无相关行业经验且跨行频繁。
- 反向匹配强制规则：①expected_salary_max > budget_max×1.3 → communication_priority 大幅扣分；②labels/highlight 的作息/福利诉求与公司实际情况冲突 → stability_risk 扣分；③年限 > 岗位要求×2.5（overqualified）→ stability_risk 扣分；④期望地点与岗位城市不符 → communication_priority 扣分；⑤total_score 必须叠加反向匹配，胜任度90但反向30的候选人 total_score 应<60、不进 top-N。"""


def _hash_obj(obj: Any) -> str:
    raw = json.dumps(obj, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


def _compact_text(text: str, limit: int = 240) -> str:
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    return text[:limit]


def build_candidate_brief(c: dict) -> dict:
    work_history = c.get("work_history") or []
    work_items = []
    if isinstance(work_history, list):
        for item in work_history[:2]:
            if not isinstance(item, dict):
                continue
            work_items.append(
                " ".join(
                    str(x or "")
                    for x in [
                        item.get("company"),
                        item.get("position"),
                        item.get("description") or item.get("desc"),
                    ]
                    if x
                )
            )
    work_summary = _compact_text(
        c.get("resume_slicing")
        or c.get("highlight")
        or "；".join(work_items),
        260,
    )

    expected_salary = c.get("expect_salary") or c.get("vue_expect_salary") or ""
    if not expected_salary and (c.get("expected_salary_min") or c.get("expected_salary_max")):
        expected_salary = f"{c.get('expected_salary_min', '')}-{c.get('expected_salary_max', '')}"

    # years=0 是有效值（应届生），不能用 or 链（0 会被当 falsy 跳过）
    years = c.get("years")
    if years is None:
        years = c.get("work_years")
    if years is None:
        years = ""

    # label_list 是 51job NLP 打好的标签，包含「回复快」「急切求职」等强信号
    # 必须去 <em> 高亮标签，否则 AI 看到的是 "<em>回复</em>快"
    raw_labels = c.get("label_list") or c.get("tags") or []
    if isinstance(raw_labels, list):
        labels = [
            re.sub(r"</?em>", "", str(l)).strip()
            for l in raw_labels
            if l and str(l).strip()
        ]
        labels = [l for l in labels if l]
    else:
        labels = []

    return {
        "userid": str(c.get("userid") or ""),
        "recent_position": c.get("recent_position") or c.get("vue_recent_position") or "",
        "recent_company": c.get("recent_company") or c.get("vue_recent_company") or "",
        "years": years,
        "education": c.get("education") or c.get("degree") or c.get("top_degree") or "",
        "age": c.get("age"),
        "expected_salary": expected_salary,
        "distance_km": c.get("distance_km") or c.get("distance"),
        "labels": labels,
        "work_summary": work_summary,
    }


def _cache_key(position: str, qualification: str, brief: dict) -> str:
    return _hash_obj({
        "position": position,
        "qualification": qualification,
        "userid": brief.get("userid"),
        "brief": brief,
    })


def load_cache(cache_file: Path) -> dict:
    if not cache_file.exists():
        return {}
    try:
        return json.loads(cache_file.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_cache(cache_file: Path, cache: dict) -> None:
    cache_file.parent.mkdir(parents=True, exist_ok=True)
    cache_file.write_text(json.dumps(cache, ensure_ascii=False, indent=2), encoding="utf-8")


def _extract_json_array(text: str) -> list[dict]:
    text = (text or "").strip()
    if not text:
        return []
    try:
        obj = json.loads(text)
        if isinstance(obj, list):
            return obj
        if isinstance(obj, dict) and isinstance(obj.get("results"), list):
            return obj["results"]
    except Exception:
        pass

    m = re.search(r"\[[\s\S]*\]", text)
    if not m:
        return []
    try:
        obj = json.loads(m.group(0))
        return obj if isinstance(obj, list) else []
    except Exception:
        return []


def _clamp_score(value) -> float:
    try:
        v = float(value)
    except (TypeError, ValueError):
        v = 0.0
    return max(0.0, min(100.0, round(v, 1)))


def _normalize_result(item: dict) -> dict | None:
    uid = str(item.get("userid") or "").strip()
    if not uid:
        return None
    out = {"userid": uid}
    for f in SCORE_FIELDS:
        out[f] = _clamp_score(item.get(f))
    return out


def build_ranking_prompt(requirement: dict, briefs: list[dict], salary_range: tuple[int, int] | None = None) -> str:
    """第一阶段粗排Prompt：仅输出总分，用于快速排序"""
    if salary_range is None:
        sr = requirement.get("_salary_range") or (6000, 15000)
        salary_range = (sr[0], sr[1]) if isinstance(sr, (list, tuple)) else (6000, 15000)
    return f"""请作为资深招聘专家，根据岗位任职资格对候选人进行批量排序评分。

{COMPANY_PROFILE}

岗位名称：{requirement.get('position', '')}
前程无忧发布职位名称：{requirement.get('position_51job', '')}
需求人数：{requirement.get('headcount', 1)}
任职资格：
{requirement.get('qualification', '')}
搜索简历关键词：{'、'.join(requirement.get('keywords') or [])}
备注：{requirement.get('remark', '')}
公司薪资 budget 范围：{salary_range[0]}-{salary_range[1]} 元/月（评分时务必考虑候选人期望是否在此范围，远超范围者反向匹配低分）

仅输出综合评分 total_score，0-100 分，越高表示越匹配。
评分时必须同时考虑「候选人胜任度」和「岗位对候选人的吸引力（反向匹配）」：
- 候选人胜任度高但期望薪资远超 budget、作息/福利诉求与公司实际情况冲突、overqualified 等情况，total_score 应大幅扣分
- labels 含「回复快」「急切求职」可适当加分，但不能抵消反向匹配扣分

候选人列表 JSON：
{json.dumps(briefs, ensure_ascii=False)}

只输出 JSON 数组，不要输出解释、Markdown 或多余文字。格式必须如下：
[
  {{"userid":"xxx","total_score":87}}
]
"""


def build_scoring_prompt(requirement: dict, briefs: list[dict], salary_range: tuple[int, int] | None = None) -> str:
    """第二阶段精评Prompt：输出全部维度分，用于最终筛选"""
    if salary_range is None:
        sr = requirement.get("_salary_range") or (6000, 15000)
        salary_range = (sr[0], sr[1]) if isinstance(sr, (list, tuple)) else (6000, 15000)
    return f"""请作为资深招聘专家，根据岗位任职资格对候选人进行批量多维评分。

{COMPANY_PROFILE}

岗位名称：{requirement.get('position', '')}
前程无忧发布职位名称：{requirement.get('position_51job', '')}
需求人数：{requirement.get('headcount', 1)}
任职资格：
{requirement.get('qualification', '')}
搜索简历关键词：{'、'.join(requirement.get('keywords') or [])}
备注：{requirement.get('remark', '')}
公司薪资 budget 范围：{salary_range[0]}-{salary_range[1]} 元/月（用于反向匹配评估）

评分维度（均 0-100 分）：
1. score_qualification_match 任职资格匹配：逐条对照硬性条件（学历/年限/专业/证书/必备技能），满足比例越高分越高，硬性条件单项不满足大幅扣分。
2. score_experience_match 经验相关性与年限：看 recent_position/recent_company/work_summary 与岗位相关性；年限过短或过长但无相关经验扣分；overqualified（年限远超岗位，如要 2 年却 8 年+）扣分（流失风险高）。
3. score_skill_match 技能与行业匹配：技能/关键词与任职资格契合度（看 work_summary、labels）；有岗位相关行业经验加分，跨行业但技能可迁移者适当扣分但保留；labels 中的岗位技能标签与任职要求的契合度。
4. score_stability_risk 稳定性与风险（越高越适合沟通）：履历稳定性（平均年限、是否频繁跳槽≤1年/份）、行业聚焦度、地域稳定性、年龄阶段合理性；overqualified 年限/学历远超岗位 → 扣分；labels/highlight 的作息/福利诉求与公司实际情况冲突 → 扣分。
5. score_communication_priority 沟通优先级=回复概率加权，四舍五入为整数：
   - 0.35 回复意愿：labels「回复快」+30、「急切求职」+30（可累加）；其他活跃/简历完整/work_summary详尽信号由模型给 0-30
   - 0.30 薪资契合：expected_salary 与 budget（{salary_range[0]}-{salary_range[1]}）差距≤20%满分；高于 budget_max 30%+给低分；远低于 budget_min（>30%）也扣分
   - 0.20 距离：distance_km，0-5km=100 / 5-15=80 / 15-30=60 / 30-50=40 / 50-80=20 / >80=0-10 / 缺失或0=50
   - 0.15 期望地点与岗位地点、行业与业务契合度
6. total_score 综合分：必须同时含「胜任度」与「反向匹配吸引力」，不能只看胜任度。参考权重 qualification25%/experience15%/skill15%/stability20%（含反向扣分）/communication25%（含反向扣分），可按岗位灵活调整，但反向匹配低分者 total_score 必须明显拉低。

候选人列表 JSON：
{json.dumps(briefs, ensure_ascii=False)}

只输出 JSON 数组，不要输出解释、Markdown 或多余文字。格式必须如下：
[
  {{"userid":"xxx","total_score":87,"score_qualification_match":90,"score_experience_match":85,"score_skill_match":88,"score_stability_risk":82,"score_communication_priority":86}}
]
"""


async def _score_ranking_batch(requirement: dict, briefs: list[dict], max_retries: int = 3) -> dict[str, dict]:
    """第一阶段粗排：仅返回总分，用于快速排序"""
    prompt = build_ranking_prompt(requirement, briefs)
    system = "你是招聘简历筛选专家，必须严格输出可解析 JSON。"
    text = await chat(prompt, system=system, max_retries=max_retries)
    if not text:
        raise RuntimeError("AI 粗排返回空响应")
    items = _extract_json_array(text)
    if not items:
        preview = text[:300].replace("\n", " ")
        raise RuntimeError(f"AI 粗排返回内容不是有效 JSON 数组: {preview}")
    results: dict[str, dict] = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        uid = str(item.get("userid") or "").strip()
        if not uid:
            continue
        # 粗排只需要total_score
        total_score = _clamp_score(item.get("total_score"))
        results[uid] = {"userid": uid, "total_score": total_score}
    return results


async def _score_batch(requirement: dict, briefs: list[dict], max_retries: int = 3) -> dict[str, dict]:
    """第二阶段精评：返回全部维度分"""
    prompt = build_scoring_prompt(requirement, briefs)
    system = "你是招聘简历筛选专家，必须严格输出可解析 JSON。"
    text = await chat(prompt, system=system, max_retries=max_retries)
    if not text:
        raise RuntimeError("AI 精评返回空响应")
    items = _extract_json_array(text)
    if not items:
        preview = text[:300].replace("\n", " ")
        raise RuntimeError(f"AI 精评返回内容不是有效 JSON 数组: {preview}")
    results: dict[str, dict] = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        normalized = _normalize_result(item)
        if normalized:
            results[normalized["userid"]] = normalized
    return results




async def _rank_chunk_with_fallback(
    position: str,
    requirement: dict,
    chunk: list[dict],
    briefs_by_uid: dict[str, dict],
    max_retries: int,
    min_split_size: int = 5,
) -> dict[str, dict]:
    """第一阶段粗排的fallback重试：自动拆半处理失败批次"""
    if not chunk:
        return {}
    briefs = [briefs_by_uid[str(c.get("userid"))] for c in chunk]
    try:
        results = await _score_ranking_batch(requirement, briefs, max_retries=max_retries)
        missing = [str(c.get("userid") or "") for c in chunk if str(c.get("userid") or "") not in results]
        if not missing:
            return results
        if len(chunk) <= min_split_size:
            log.error(f"[{position}] AI 粗排缺少 {len(missing)}/{len(chunk)} 个结果: {missing[:5]}")
            return results
        log.warning(f"[{position}] AI 粗排返回不足，缺 {len(missing)}/{len(chunk)}，拆小批次重试")
    except Exception as e:
        if len(chunk) <= min_split_size:
            log.error(f"[{position}] AI 粗排失败（{len(chunk)}人）: {e}")
            return {}
        log.warning(f"[{position}] AI 批次粗排失败（{len(chunk)}人），拆半重试: {e}")

    mid = max(1, len(chunk) // 2)
    left = await _rank_chunk_with_fallback(position, requirement, chunk[:mid], briefs_by_uid, max_retries, min_split_size)
    right = await _rank_chunk_with_fallback(position, requirement, chunk[mid:], briefs_by_uid, max_retries, min_split_size)
    merged = dict(left)
    merged.update(right)
    return merged


async def _score_chunk_with_fallback(
    position: str,
    requirement: dict,
    chunk: list[dict],
    briefs_by_uid: dict[str, dict],
    max_retries: int,
) -> dict[str, dict]:
    """第二阶段精评的fallback重试：自动拆半处理失败批次"""
    if not chunk:
        return {}
    briefs = [briefs_by_uid[str(c.get("userid"))] for c in chunk]
    try:
        results = await _score_batch(requirement, briefs, max_retries=max_retries)
        missing = [str(c.get("userid") or "") for c in chunk if str(c.get("userid") or "") not in results]
        if not missing:
            return results
        if len(chunk) == 1:
            log.error(f"[{position}] AI 精评缺少单人结果: {missing[0]}")
            return results
        log.warning(f"[{position}] AI 精评返回不足，缺 {len(missing)}/{len(chunk)}，拆小批次重试")
    except Exception as e:
        if len(chunk) == 1:
            uid = str(chunk[0].get("userid") or "")
            log.error(f"[{position}] AI 单人精评失败 userid={uid}: {e}")
            return {}
        log.warning(f"[{position}] AI 批次精评失败（{len(chunk)}人），拆半重试: {e}")

    mid = max(1, len(chunk) // 2)
    left = await _score_chunk_with_fallback(position, requirement, chunk[:mid], briefs_by_uid, max_retries)
    right = await _score_chunk_with_fallback(position, requirement, chunk[mid:], briefs_by_uid, max_retries)
    merged = dict(left)
    merged.update(right)
    return merged


async def score_candidates_for_position(
    position: str,
    candidates: list[dict],
    requirement: dict,
    cache_file: Path,
    batch_size: int = 5,
    select_count: int = 30,
    ranking_batch_threshold: int = 10,
    cache_enabled: bool = True,
    max_retries: int = 3,
    shared_cache: dict | None = None,
    cache_lock: asyncio.Lock | None = None,
) -> list[dict]:
    if not candidates:
        return []

    own_lock = cache_lock is None
    if cache_lock is None:
        cache_lock = asyncio.Lock()
    if shared_cache is not None:
        cache = shared_cache
    else:
        cache = load_cache(cache_file) if cache_enabled else {}
    briefs_by_uid: dict[str, dict] = {}
    to_score: list[dict] = []

    for c in candidates:
        uid = str(c.get("userid") or "")
        if not uid:
            continue
        brief = build_candidate_brief(c)
        briefs_by_uid[uid] = brief
        key = _cache_key(position, requirement.get("qualification", ""), brief)
        cached = cache.get(key) if cache_enabled else None
        if cached and not cached.get("ai_score_failed") and cached.get("ai_score_stage") != "ranking_only":
            c.update(cached)
        else:
            c["_ai_cache_key"] = key
            to_score.append(c)

    log.info(f"[{position}] AI 评分：总数 {len(candidates)}，缓存命中 {len(candidates)-len(to_score)}，待评分 {len(to_score)}")

    # 动态阶梯逻辑：根据待评分人数和需要选取的人数，决定是否使用两阶段
    # 省成本原则：待评分人数 > 精评人数 × 1.5 时，先粗评全量再精评 Top N
    total_to_score = len(to_score)
    # 精评人数阶梯计算：保证有足够的候选避免遗漏，同时控制调用量
    if select_count <= 10:
        detailed_score_count = select_count * 3  # 小量选取，多留缓冲
    elif select_count <= 30:
        detailed_score_count = int(select_count * 2.5)  # 中等选取，适中缓冲
    else:
        detailed_score_count = select_count * 2 + 10  # 大量选取，适当缓冲
    # 精评人数上限不能超过总待评人数
    detailed_score_count = min(detailed_score_count, total_to_score)
    # 下限保护：至少 5 人（避免极小样本也走两阶段反而浪费）
    detailed_score_count = max(detailed_score_count, 5)

    if total_to_score <= detailed_score_count:
        # 人数较少，直接全量精评，不需要两阶段
        log.info(f"[{position}] 待评分人数{total_to_score} <= 精评阈值{detailed_score_count}，直接全量精评")
        for start in range(0, len(to_score), batch_size):
            chunk = to_score[start:start + batch_size]
            results = await _score_chunk_with_fallback(position, requirement, chunk, briefs_by_uid, max_retries)

            missing_uids = [str(c.get("userid") or "") for c in chunk if str(c.get("userid") or "") not in results]
            if missing_uids:
                log.error(f"[{position}] AI 精评最终缺少 {len(missing_uids)} 个候选人，标记失败并给 0 分: {missing_uids[:5]}")

            async with cache_lock:
                for c in chunk:
                    uid = str(c.get("userid") or "")
                    result = results.get(uid)
                    if result:
                        c.update(result)
                        c["ai_score_failed"] = False
                    else:
                        for f in SCORE_FIELDS:
                            c[f] = 0
                        c["ai_score_failed"] = True
                    key = c.pop("_ai_cache_key", "")
                    if cache_enabled and key and not c.get("ai_score_failed"):
                        cache[key] = {f: c.get(f, 0) for f in SCORE_FIELDS}
                        cache[key]["ai_score_failed"] = False
                        cache[key]["ai_score_stage"] = "full"
                if cache_enabled and own_lock:
                    save_cache(cache_file, cache)
            log.info(f"[{position}] AI 批量精评完成 {min(start + batch_size, len(to_score))}/{len(to_score)}")
    else:
        # 人数较多，使用两阶段评分
        log.info(f"[{position}] 待评分人数{total_to_score} > 精评阈值{detailed_score_count}，启动两阶段评分")

        ranking_chunk_size = total_to_score if total_to_score <= ranking_batch_threshold else ranking_batch_threshold
        # 第一阶段：全量粗排，仅获取总分
        log.info(f"[{position}] 第一阶段：全量粗排，批次大小{ranking_chunk_size}")
        ranking_results: dict[str, dict] = {}
        for start in range(0, len(to_score), ranking_chunk_size):
            chunk = to_score[start:start + ranking_chunk_size]
            chunk_results = await _rank_chunk_with_fallback(position, requirement, chunk, briefs_by_uid, max_retries)
            ranking_results.update(chunk_results)
            log.info(f"[{position}] AI 批量粗排完成 {min(start + ranking_chunk_size, len(to_score))}/{len(to_score)}")

        # 处理粗排失败的候选人，给0分
        missing_uids = [str(c.get("userid") or "") for c in to_score if str(c.get("userid") or "") not in ranking_results]
        if missing_uids:
            log.error(f"[{position}] AI 粗排最终缺少 {len(missing_uids)} 个候选人，给0分: {missing_uids[:5]}")
            for uid in missing_uids:
                ranking_results[uid] = {"userid": uid, "total_score": 0}

        # 按总分降序排序，取Top N进行精评
        to_score_sorted = sorted(
            to_score,
            key=lambda c: ranking_results[str(c.get("userid") or "")]["total_score"],
            reverse=True
        )
        to_score_detailed = to_score_sorted[:detailed_score_count]
        log.info(f"[{position}] 第二阶段：Top {detailed_score_count} 精评，批次大小{batch_size}")

        # 第二阶段：对Top N进行精评，获取所有维度分
        detailed_results: dict[str, dict] = {}
        for start in range(0, len(to_score_detailed), batch_size):
            chunk = to_score_detailed[start:start + batch_size]
            chunk_results = await _score_chunk_with_fallback(position, requirement, chunk, briefs_by_uid, max_retries)
            detailed_results.update(chunk_results)
            log.info(f"[{position}] AI 批量精评完成 {min(start + batch_size, len(to_score_detailed))}/{len(to_score_detailed)}")

        missing_detailed_uids = [str(c.get("userid") or "") for c in to_score_detailed if str(c.get("userid") or "") not in detailed_results]
        if missing_detailed_uids:
            log.error(f"[{position}] AI 精评最终缺少 {len(missing_detailed_uids)} 个候选人，标记失败并给 0 分: {missing_detailed_uids[:5]}")

        detailed_uids = {str(c.get("userid") or "") for c in to_score_detailed}
        detailed_floor = min((r["total_score"] for r in detailed_results.values()), default=0)
        ranking_only_cap = max(0.0, detailed_floor - 0.1)

        async with cache_lock:
            for c in to_score:
                uid = str(c.get("userid") or "")
                if uid in detailed_results:
                    c.update(detailed_results[uid])
                    c["ai_score_failed"] = False
                    c["ai_score_stage"] = "full"
                    key = c.pop("_ai_cache_key", "")
                    if cache_enabled and key:
                        cache[key] = {f: c.get(f, 0) for f in SCORE_FIELDS}
                        cache[key]["ai_score_failed"] = False
                        cache[key]["ai_score_stage"] = "full"
                elif uid in detailed_uids:
                    for f in SCORE_FIELDS:
                        c[f] = 0
                    c["ai_score_failed"] = True
                    c["ai_score_stage"] = "failed"
                    c.pop("_ai_cache_key", "")
                else:
                    c["total_score"] = min(ranking_results[uid]["total_score"], ranking_only_cap)
                    for f in SCORE_FIELDS:
                        if f != "total_score":
                            c[f] = 0
                    c["ai_score_failed"] = False
                    c["ai_score_stage"] = "ranking_only"
                    c.pop("_ai_cache_key", "")
            if cache_enabled and own_lock:
                save_cache(cache_file, cache)

        old_cost_units = total_to_score / max(1, batch_size)
        new_cost_units = total_to_score / max(1, ranking_chunk_size) / 3 + len(to_score_detailed) / max(1, batch_size)
        saved_ratio = max(0.0, (1 - new_cost_units / max(1, old_cost_units)) * 100)
        log.info(f"[{position}] 两阶段评分完成，预计节省模型调用成本 {saved_ratio:.1f}%")

    for c in candidates:
        c.pop("_ai_cache_key", None)
        for f in SCORE_FIELDS:
            c[f] = _clamp_score(c.get(f))

    return candidates


def score_candidates_sync(
    position: str,
    candidates: list[dict],
    requirement: dict,
    cache_file: Path,
    batch_size: int = 5,
    select_count: int = 30,
    ranking_batch_threshold: int = 10,
    cache_enabled: bool = True,
    max_retries: int = 3,
) -> list[dict]:
    return asyncio.run(score_candidates_for_position(
        position=position,
        candidates=candidates,
        requirement=requirement,
        cache_file=cache_file,
        batch_size=batch_size,
        select_count=select_count,
        ranking_batch_threshold=ranking_batch_threshold,
        cache_enabled=cache_enabled,
        max_retries=max_retries,
    ))
