"""5 维评分（规则化）"""
from typing import Optional

# ============ 距离评分（用户已确认：直接用 51job 列表卡片字段）============

def score_distance(distance_km: Optional[float]) -> int:
    """距离评分（满分 15）

    <2km=15
    2-10km=15→10 线性
    10-20km=10→5 线性
    20-40km=5→1 线性
    >40km=0
    """
    if distance_km is None or distance_km < 0:
        return 0
    if distance_km < 2:
        return 15
    if distance_km <= 10:
        return int(15 - (distance_km - 2) / 8 * 5)
    if distance_km <= 20:
        return int(10 - (distance_km - 10) / 10 * 5)
    if distance_km <= 40:
        return int(5 - (distance_km - 20) / 20 * 4)
    return 0


# ============ 工作经验评分 ============

def score_work_exp(candidate_years: Optional[int], min_required: int = 2) -> int:
    """工作经验评分（满分 25）

    >= 2 年（满足要求）= 25
    1-2 年 = 15
    < 1 年（含应届）= 8
    """
    if candidate_years is None:
        return 8
    if candidate_years >= min_required:
        return 25
    if candidate_years >= 1:
        return 15
    return 8


# ============ 学历评分 ============

_EDU_SCORE = {"博士": 15, "硕士": 15, "研究生": 15, "本科": 12, "大专": 8, "中专": 5, "高中": 3}


def score_edu(education: Optional[str]) -> int:
    if not education:
        return 0
    return _EDU_SCORE.get(education.strip(), 0)


# ============ 薪资期望评分（双向评估）============

def score_salary(
    expected_min: Optional[int],
    expected_max: Optional[int],
    budget_min: int = 6000,
    budget_max: int = 15000,
) -> int:
    """薪资期望评分（满分 20）— 双向评估

    评分逻辑（同时考虑「我们看得起候选人」和「候选人看得起我们」）：
    - 候选人期望落在 [budget_min, budget_max] = 20（双方都接受，最佳匹配）
    - 候选人期望略低于 budget_min（偏离 0-30%）= 16（候选人有惊喜，但 overqualified 风险轻微）
    - 候选人期望远低于 budget_min（偏离 >30%）= 6（overqualified 嫌弃，流失风险高）
    - 候选人期望略高于 budget_max（偏离 0-20%）= 14（候选人有落差但可协商）
    - 候选人期望高于 budget_max 20-50% = 6（候选人有明显落差）
    - 候选人期望远高于 budget_max（>50%）= 4（候选人不来，回复率极低）
    - 候选人期望缺失 = 8（中性，不奖不罚）
    """
    if expected_min is None and expected_max is None:
        return 8
    exp = (expected_min + expected_max) / 2 if expected_min and expected_max else (expected_min or expected_max)

    if budget_min <= exp <= budget_max:
        return 20

    if exp < budget_min:
        # 候选人期望低于我们 budget 下限：可能是 overqualified 或随便投
        diff_ratio = (budget_min - exp) / budget_min
        if diff_ratio <= 0.30:
            return 16  # 略低于下限：候选人有惊喜，轻微 overqualified 风险
        return 6     # 远低于下限：overqualified，流失风险高

    # exp > budget_max：候选人期望高于我们 budget 上限（公司薪资偏低的劣势暴露）
    diff_ratio = (exp - budget_max) / budget_max
    if diff_ratio <= 0.20:
        return 14  # 略高于上限：可协商
    if diff_ratio <= 0.50:
        return 6   # 高于上限较多：候选人有明显落差
    return 4       # 远高于上限：候选人不来


# ============ 职能匹配评分 ============

def score_skills(jd_keywords: list[str], candidate: dict) -> int:
    """职能匹配评分（满分 25）

    用分词软命中：
    - 把 candidate 的 recent_position / expected_function / 全部工作历史(position/company/content)
      / industry / highlight / resume_slicing / label_list 拼成 haystack
    - 对每个关键词：
        * 整词命中 = 1.0
        * 关键词的任一 2 字以上子串命中 = 0.5
    - matched_score / len(jd_keywords) × 25
    """
    if not jd_keywords:
        return 0

    haystack_parts = []
    for k in ("recent_position", "expected_function", "vue_recent_position",
              "industry", "highlight", "resume_slicing", "vue_recent_company"):
        v = candidate.get(k)
        if v:
            haystack_parts.append(str(v))
    for wh in candidate.get("work_history", []) or []:
        for k in ("position", "company", "content", "description"):
            v = wh.get(k) if isinstance(wh, dict) else None
            if v:
                haystack_parts.append(str(v))
    labels = candidate.get("label_list") or []
    for l in labels:
        if l:
            haystack_parts.append(str(l))
    tags = candidate.get("tags") or []
    for t in tags:
        if t:
            haystack_parts.append(str(t))

    haystack = " ".join(haystack_parts)
    if not haystack:
        return 0

    matched_score = 0.0
    for kw in jd_keywords:
        if not kw:
            continue
        kw_norm = kw.strip()
        if not kw_norm:
            continue
        if kw_norm in haystack:
            matched_score += 1.0
            continue
        # 子串软命中：取关键词 2 字滑窗，任一击中 = 0.5
        hit = False
        if len(kw_norm) >= 2:
            for i in range(len(kw_norm) - 1):
                sub = kw_norm[i : i + 2]
                if sub in haystack:
                    hit = True
                    break
        if hit:
            matched_score += 0.5

    ratio = matched_score / len(jd_keywords)
    if ratio > 1.0:
        ratio = 1.0
    return int(round(ratio * 25))


# ============ 综合评分 ============

def total_score(
    candidate: dict,
    jd_keywords: list[str],
    work_years_min: int = 2,
    salary_range: tuple[int, int] = (6000, 15000),
) -> dict:
    """返回 5 维分 + 总分"""
    distance = candidate.get("distance_km")
    years = candidate.get("years")
    edu = candidate.get("education")
    sal_min = candidate.get("expected_salary_min")
    sal_max = candidate.get("expected_salary_max")

    return {
        "score_work_exp": score_work_exp(years, work_years_min),
        "score_edu": score_edu(edu),
        "score_skills": score_skills(jd_keywords, candidate),
        "score_salary": score_salary(sal_min, sal_max, salary_range[0], salary_range[1]),
        "score_distance": score_distance(distance),
    }


if __name__ == "__main__":
    # 自检
    assert score_distance(1.5) == 15
    assert score_distance(5) >= 10
    assert score_distance(15) <= 10
    assert score_distance(50) == 0
    assert score_work_exp(5, 2) == 25
    assert score_work_exp(1, 2) == 15
    assert score_work_exp(0, 2) == 8
    assert score_edu("本科") == 12
    assert score_edu("硕士") == 15
    # 薪资双向评分自检
    assert score_salary(8000, 10000, 6000, 15000) == 20   # 落在区间：满分
    assert score_salary(5000, 5500, 6000, 15000) == 16    # 略低于下限（偏离<30%）：候选人有惊喜
    assert score_salary(3000, 4000, 6000, 15000) == 6     # 远低于下限（偏离>30%）：overqualified
    assert score_salary(16000, 17000, 6000, 15000) == 14  # 略高于上限（偏离<20%）：可协商
    assert score_salary(18000, 20000, 6000, 15000) == 6   # 高于上限 20-50%：明显落差
    assert score_salary(30000, 35000, 6000, 15000) == 4   # 远高于上限（>50%）：候选人不来
    assert score_salary(None, None, 6000, 15000) == 8     # 期望缺失：中性
    assert score_skills(["抖音运营", "商品卡"], {"recent_position": "抖音运营经理"}) >= 12
    print("scorer.py ok")
