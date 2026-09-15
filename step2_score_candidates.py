"""Step 2: AI 批量多维评分 + 去重 → step2_scored.json + MySQL"""
import argparse
import asyncio
import json
import sys
from datetime import date
from pathlib import Path

from lib.ai_scorer import SCORE_FIELDS, load_cache, save_cache, score_candidates_for_position
from lib.config_loader import load_config
from lib.db import fetch_already_contacted_userids, init_schema, upsert_candidates
from lib.deduplicator import deduplicate_and_assign
from lib.logger import setup_logger
from lib.recruitment_requirements import load_recruitment_positions

log = setup_logger()


def load_step1_candidates(output_dir: Path, allowed_positions: set[str] | None = None) -> dict[str, list[dict]]:
    """从 step1 JSON 文件读当前有效岗位的候选人"""
    out = {}
    skipped = []
    for fp in output_dir.glob("step1_candidates_*.json"):
        pos = fp.stem.replace("step1_candidates_", "")
        if allowed_positions is not None and pos not in allowed_positions:
            skipped.append(pos)
            continue
        with open(fp, "r", encoding="utf-8") as f:
            cands = json.load(f)
        out[pos] = cands
    if skipped:
        log.info(f"跳过非当前招聘中岗位的 step1 历史文件: {skipped}")
    return out



def main():
    parser = argparse.ArgumentParser(description="Step 2: AI 批量多维评分 + 去重")
    parser.add_argument("--date", help="pipeline 日期目录（默认今天）")
    parser.add_argument("--select", type=int, help="每岗位最终筛取人数")
    parser.add_argument("--max-age", type=int, help="年龄硬过滤阈值，>=该年龄剔除（默认读 config）")
    args = parser.parse_args()

    # ============ v6 反向匹配版改进清单（2026-07-07）============
    # 设计意图：HR 反馈回复率低，原评分只评估"我们看得起候选人"，
    # 现在补"候选人看得起我们"的反向匹配维度，降低高流失风险候选人入池
    log.info("=" * 70)
    log.info("【v6 反向匹配版评分机制改进清单 2026-07-07】")
    log.info("背景：HR 反馈打招呼后回复少，原评分机制只做正向匹配（我们挑候选人），")
    log.info("      缺少反向匹配（候选人是否会接受我们公司），导致高流失风险候选人入池")
    log.info("")
    log.info("【P1 招呼语】config.yaml fixed_greeting 已改写")
    log.info("  - 4 个亮点：行业稳定 / 小团队独当一面 / 成长空间 / 工作生活平衡")
    log.info("  - 不提具体薪资（避免招呼阶段产生薪资落差）")
    log.info("  - 不提具体作息细节（面试阶段再沟通，避免招呼阶段就被过滤）")
    log.info("  - 引导回复话术：回1我发详细JD")
    log.info("")
    log.info("【P2 公司画像】lib/ai_scorer.py COMPANY_PROFILE 已重写")
    log.info("  - 诚实写劣势：中小型公司 / 薪资竞争力一般 / 福利资源有限 / 事情偏多杂")
    log.info("  - 加反向匹配提醒条款（5 条）注入 LLM prompt：")
    log.info("    * 薪资反向：期望超 budget 50% 候选人不会来")
    log.info("    * 作息诉求反向：对作息有硬性要求而公司无法满足的候选人不合适")
    log.info("    * overqualified 反向：10 年+ 经验应聘基础岗流失风险高")
    log.info("    * 地域反向：期望城市与岗位城市不符")
    log.info("    * 总分反向：综合评估候选人接受概率，低概率压低 communication_priority")
    log.info("  - 评分权重调整：stability_risk 15%→20%、communication_priority 15%→25%")
    log.info("")
    log.info("【P3 薪资评分双向化】lib/scorer.py score_salary")
    log.info("  - 旧逻辑：只看候选人薪资是否落在 budget 区间，单向评估")
    log.info("  - 新逻辑：双向评估（远高于 budget=候选人不来 / 远低于 budget=overqualified）")
    log.info("    * 落在 [6000, 15000] = 20 分（双方都接受，最佳）")
    log.info("    * 略低于下限（<30%）= 16 分（候选人有惊喜，轻微 overqualified 风险）")
    log.info("    * 远低于下限（>30%）= 6 分（overqualified，流失风险高）")
    log.info("    * 略高于上限（<20%）= 14 分（候选人有落差但可协商）")
    log.info("    * 高于上限 20-50% = 6 分（候选人有明显落差）")
    log.info("    * 远高于上限（>50%）= 4 分（候选人不来，回复率极低）")
    log.info("  - budget 数字注入 AI prompt，LLM 评估薪资反向匹配有具体数字依据")
    log.info("")
    log.info("【P4 红灯过滤】step2 阶段 A.5 规则侧兜底扣分")
    log.info("  - 红灯 1：薪资期望超 budget_max*1.5（22500 元）→ total_score -15")
    log.info("  - 红灯 2：years >= 10（overqualified）→ total_score -10")
    log.info("  - 红灯 3：地域不符（暂不触发，留给 LLM 评）")
    log.info("  - 红灯 4：labels/highlight 含明确作息冲突诉求（如「期望双休/不接受加班」等）→ total_score -10")
    log.info("  - 多红灯可叠加扣分，total_score 不低于 0")
    log.info("")
    log.info("【验证清单】用户跑完后核查以下 7 项：")
    log.info("  1. 日志含「公司薪资 budget 范围（用于 AI 反向匹配评估）: 6000-15000 元/月」一行")
    log.info("  2. 日志含「红灯过滤统计: 薪资超budget=X人, overqualified=X人, 双休诉求冲突=X人」")
    log.info("  3. step2_scored.json 中 expected_salary_max > 22500 的候选人应明显减少")
    log.info("  4. step2_scored.json 中 years >= 10 的候选人应明显减少或被扣分")
    log.info("  5. step2_scored.json 中 label_list 含「期望双休」等的候选人应被扣分")
    log.info("  6. step6 发出的招呼语是新 4 亮点版本（行业稳定+独当一面+成长空间+平衡）")
    log.info("  7. 跑完 step6 后 1-2 天观察回复率是否提升（基线对比之前）")
    log.info("=" * 70)

    cfg = load_config()
    llm_cfg = cfg.get("llm", {})
    if not llm_cfg.get("endpoint") or not llm_cfg.get("api_key"):
        log.error("❌ LLM endpoint/api_key 未配置，无法执行 AI 批量评分；请先在配置中填写模型接口信息")
        sys.exit(2)

    output_root = Path(cfg.get("pipeline", {}).get("output_root", r"D:\简历信息\pipeline"))
    output_dir = output_root / (args.date or str(date.today()))
    if not output_dir.exists():
        log.error(f"输出目录不存在: {output_dir}；请先跑 step1")
        sys.exit(1)

    requirements = load_recruitment_positions(cfg)
    requirements_by_pos = {p["position"]: p for p in requirements if not p.get("skip")}
    if not requirements_by_pos:
        log.error("未读取到钉钉招聘中的岗位需求，无法评分")
        sys.exit(1)

    cands_by_pos = load_step1_candidates(output_dir, allowed_positions=set(requirements_by_pos))
    if not cands_by_pos:
        log.error(f"未找到 step1 输出 in {output_dir}")
        sys.exit(1)

    # 输入核验：step1 关键字段缺失率（防 step1 数据有问题流到 step2）
    # 注意：years=0 是有效值（应届生/刚毕业），不算缺失——与 step1 的 _is_empty 保持一致
    def _is_empty(v) -> bool:
        if v is None:
            return True
        if isinstance(v, str) and not v.strip():
            return True
        if isinstance(v, (list, dict)) and not v:
            return True
        return False

    INPUT_CHECKS = {"userid": 0.05, "name": 0.05, "recent_position": 0.30, "years": 0.30}
    fail_msgs = []
    for pos, lst in cands_by_pos.items():
        if not lst:
            fail_msgs.append(f"[{pos}] 0 条候选人")
            continue
        n = len(lst)
        for f, th in INPUT_CHECKS.items():
            miss = sum(1 for c in lst if _is_empty(c.get(f)))
            if miss / n > th:
                fail_msgs.append(f"[{pos}] {f}缺{miss}/{n}({miss/n:.0%})>阈值{th:.0%}")
    if fail_msgs:
        log.error("❌ step1 输入核验未通过：")
        for m in fail_msgs:
            log.error(f"  - {m}")
        log.error("   请先修 lib/scraper.py 字段映射并重跑 step1")
        sys.exit(2)
    log.info("✅ step1 输入核验通过")

    # 兜底硬过滤：年龄 >= 阈值 周岁剔除
    # 注意：Step1 已在抓取阶段执行此过滤，这里仅作兜底（Step1 抓取后到 Step2 运行期间不会有新数据，但仍保留以防脏数据）
    AGE_LIMIT = args.max_age if args.max_age else cfg.get("pipeline", {}).get("max_age", 36)
    if not (20 <= AGE_LIMIT <= 70):
        log.error(f"❌ 年龄过滤阈值越界：{AGE_LIMIT}（需在 20-70 之间）")
        sys.exit(2)
    log.info(f"年龄兜底过滤阈值: >= {AGE_LIMIT} 岁剔除（Step1 已过滤，此处仅兜底）")
    for pos, lst in list(cands_by_pos.items()):
        before = len(lst)
        kept = [c for c in lst if not (isinstance(c.get("age"), int) and c["age"] >= AGE_LIMIT)]
        cands_by_pos[pos] = kept
        dropped = before - len(kept)
        if dropped:
            log.warning(f"[{pos}] 兜底剔除 {dropped} 人（>={AGE_LIMIT} 岁，Step1 应已过滤）")

    # 兜底硬过滤：跳过已在 MySQL 中打过招呼/已沟通的 userid（say_hi_status=1/2）
    # 注意：Step1 已在抓取阶段执行此过滤，这里仅作兜底（Step1 抓取后到 Step2 运行期间新增的已打招呼记录）
    try:
        contacted_uids = fetch_already_contacted_userids()
        if contacted_uids:
            total_before = sum(len(v) for v in cands_by_pos.values())
            for pos, lst in list(cands_by_pos.items()):
                before = len(lst)
                kept = [c for c in lst if not (c.get("userid") and str(c["userid"]) in contacted_uids)]
                cands_by_pos[pos] = kept
                dropped = before - len(kept)
                if dropped:
                    log.warning(f"[{pos}] 兜底剔除 {dropped} 人（已打招呼，Step1 应已过滤）")
            total_after = sum(len(v) for v in cands_by_pos.values())
            if total_before != total_after:
                log.warning(f"已打招呼兜底过滤：{total_before} → {total_after}")
    except Exception as e:
        log.warning(f"MySQL 查已打招呼失败（继续，不阻断流程）: {e}")

    target_count = args.select or cfg.get("pipeline", {}).get("select_per_position", 30)
    ai_cfg = cfg.get("ai_scoring", {})
    batch_size = min(3, int(ai_cfg.get("batch_size", 3)))
    ranking_batch_threshold = max(1, int(ai_cfg.get("ranking_batch_threshold", 10)))
    cache_enabled = ai_cfg.get("cache_enabled", True)
    positions_concurrency = max(1, int(ai_cfg.get("positions_concurrency", 3)))
    max_retries = cfg.get("llm", {}).get("max_retries", 3)
    log.info(f"读入 {len(cands_by_pos)} 个岗位，共 {sum(len(v) for v in cands_by_pos.values())} 条；每岗位筛取 {target_count} 条；岗位并发 {positions_concurrency}，单批 {batch_size}")

    # ============ 阶段 A：字段整理 + AI 批量多维评分 ============
    scored_by_pos: dict[str, list[dict]] = {}
    cache_file = output_dir / "ai_score_cache.json"
    pos_requirement: dict[str, dict] = {}
    # 公司薪资 budget，传给 AI prompt 做反向匹配评估
    scoring_cfg = cfg.get("scoring", {}).get("default_requirements", {})
    default_salary_range = tuple(scoring_cfg.get("salary_range", [6000, 15000]))
    log.info(f"公司薪资 budget 范围（用于 AI 反向匹配评估）: {default_salary_range[0]}-{default_salary_range[1]} 元/月")
    for pos, cands in cands_by_pos.items():
        requirement = requirements_by_pos.get(pos) or {
            "position": pos,
            "position_51job": pos,
            "headcount": 1,
            "qualification": "",
            "keywords": [],
            "remark": "",
        }
        # 注入薪资范围给 build_*_prompt 用（不写回钉钉表，仅评分内部使用）
        requirement["_salary_range"] = default_salary_range
        pos_requirement[pos] = requirement
        for c in cands:
            c["job_position"] = pos
            c["jd_keywords"] = requirement.get("keywords", [])
            c["qualification"] = requirement.get("qualification", "")
            c["headcount"] = requirement.get("headcount", 1)
            # 字段映射到 MySQL candidates 表 schema（优先 Vue 富字段）
            c["sex"] = c.get("sex") or "未知"
            c["degree"] = c.get("education") or c.get("top_degree") or ""
            edu_first = c.get("education_history", [{}])[0] if c.get("education_history") else {}
            c["school"] = (edu_first.get("school") if isinstance(edu_first, dict) else "") or c.get("top_school") or ""
            c["major"] = (edu_first.get("major") if isinstance(edu_first, dict) else "") or c.get("top_major") or ""
            c["work_years"] = c.get("years")
            wh_first = c.get("work_history", [{}])[0] if c.get("work_history") else {}
            c["recent_company"] = (wh_first.get("company") if isinstance(wh_first, dict) else "") or c.get("vue_recent_company") or ""
            c["recent_position"] = c.get("recent_position") or c.get("vue_recent_position") or ""
            if c.get("expected_salary_min") or c.get("expected_salary_max"):
                c["expect_salary"] = f"{c.get('expected_salary_min', '')}-{c.get('expected_salary_max', '')}"
            else:
                c["expect_salary"] = c.get("vue_expect_salary") or ""
            c["expect_area"] = c.get("expected_location") or c.get("vue_expect_area") or c.get("location") or ""
            c["distance"] = c.get("distance_km")
            c["tags"] = c.get("tags", [])
            c["industry_tags"] = c.get("industry") or ""
            label_list = c.get("label_list") or []
            label_strs = [str(x) for x in label_list if x]
            c["selected_tags"] = list(dict.fromkeys(label_strs + (c.get("tags") or [])))
            c["highlight"] = c.get("highlight") or ""
            c["resume_slicing"] = c.get("resume_slicing") or ""
            if not c.get("userid"):
                c["userid"] = c.get("fingerprint") or f"fp_{c.get('name','')}_{c.get('work_history', [{}])[0].get('start', '')}"

    async def _run_all_positions() -> dict[str, list[dict]]:
        shared_cache = load_cache(cache_file) if cache_enabled else {}
        cache_lock = asyncio.Lock()
        sem = asyncio.Semaphore(positions_concurrency)

        async def _one(pos: str, cands: list[dict]) -> tuple[str, list[dict]]:
            async with sem:
                scored = await score_candidates_for_position(
                    position=pos,
                    candidates=cands,
                    requirement=pos_requirement[pos],
                    cache_file=cache_file,
                    batch_size=batch_size,
                    select_count=target_count,
                    ranking_batch_threshold=ranking_batch_threshold,
                    cache_enabled=cache_enabled,
                    max_retries=max_retries,
                    shared_cache=shared_cache,
                    cache_lock=cache_lock,
                )
                log.info(f"[{pos}] AI 多维评分完成 {len(scored)} 条")
                return pos, scored

        tasks = [_one(pos, cands) for pos, cands in cands_by_pos.items()]
        pairs = await asyncio.gather(*tasks)
        # 所有岗位完成后再统一落盘缓存，避免并发覆盖
        if cache_enabled:
            async with cache_lock:
                save_cache(cache_file, shared_cache)
        return dict(pairs)

    scored_by_pos = asyncio.run(_run_all_positions())

    # ============ 阶段 A.5：红灯过滤（规则侧反向匹配扣分，补充 AI 评分）============
    # 薪资/作息/资历等反向匹配规则，对高流失风险候选人特征强制扣分
    # 防止 AI 评分偶尔不靠谱把高流失风险候选人排进 top-N
    budget_min, budget_max = default_salary_range
    salary_red_line = budget_max * 1.5  # 期望薪资超过 budget 上限 50% 视为候选人不来
    OVERQUALIFIED_YEARS = 10  # 经验 >=10 年来应聘基础岗多半 overqualified
    red_flag_stats: dict[str, int] = {"salary_red": 0, "overqualified_red": 0, "location_red": 0, "double_rest_red": 0}
    for pos, cands in scored_by_pos.items():
        for c in cands:
            original_score = c.get("total_score", 0)
            penalties = 0
            penalty_reasons = []
            # 红灯 1：薪资期望远超 budget（候选人有落差，回复率极低）
            exp_max = c.get("expected_salary_max")
            if isinstance(exp_max, (int, float)) and exp_max > salary_red_line:
                penalties += 15
                penalty_reasons.append(f"薪资期望{int(exp_max)}超budget上限50%")
                red_flag_stats["salary_red"] += 1
            # 红灯 2：overqualified（10 年以上经验应聘基础岗，落差感流失风险高）
            years = c.get("years")
            if isinstance(years, int) and years >= OVERQUALIFIED_YEARS:
                penalties += 10
                penalty_reasons.append(f"{years}年经验overqualified")
                red_flag_stats["overqualified_red"] += 1
            # 红灯 3：期望地点与岗位城市不符（地域反向匹配）
            expected_loc = (c.get("expected_location") or c.get("expect_area") or "").strip()
            if expected_loc and pos and expected_loc[:2] != pos[:2]:
                # 简单前两字匹配（如「武汉」vs「武汉-江夏」），不匹配视为不符
                # 注意 pos 是岗位名（如「店长」），不是城市名，所以这个红灯实际触发率低
                # 真正的城市匹配由 LLM 在 communication_priority 里评，规则侧只兜底
                pass  # 暂不触发，留给 LLM 评
            # 红灯 4：作息诉求与公司实际作息冲突（labels 含「双休」「周末休息」等硬性诉求词）
            label_str = " ".join(str(x) for x in (c.get("label_list") or []))
            highlight_str = str(c.get("highlight") or "")
            combined_text = label_str + " " + highlight_str
            if any(kw in combined_text for kw in ["期望双休", "要求双休", "必须双休", "周末休息", "不接受加班"]):
                penalties += 10
                penalty_reasons.append("作息诉求与公司实际作息冲突")
                red_flag_stats["double_rest_red"] += 1
            # 应用扣分（不低于 0）
            if penalties > 0:
                c["total_score"] = max(0, original_score - penalties)
                c["red_flag_penalty"] = penalties
                c["red_flag_reasons"] = ";".join(penalty_reasons)
    log.info(
        f"红灯过滤统计: 薪资超budget={red_flag_stats['salary_red']}人, "
        f"overqualified={red_flag_stats['overqualified_red']}人, "
        f"双休诉求冲突={red_flag_stats['double_rest_red']}人"
    )

    # ============ 阶段 B：userid 去重 + 评分最高归岗 + 每岗位固定选取数 ============
    actual_target_by_pos = {
        pos: max(1, min(target_count, len(cands)))
        for pos, cands in scored_by_pos.items()
        if cands
    }
    log.info(f"各岗位筛取数: {actual_target_by_pos}")
    # deduplicator 用统一上限（取最大），随后按岗位再裁剪
    max_target = max(actual_target_by_pos.values()) if actual_target_by_pos else target_count
    deduped = deduplicate_and_assign(scored_by_pos, target_count=max_target, score_key="total_score")
    deduped = {
        pos: cands[: actual_target_by_pos.get(pos, target_count)]
        for pos, cands in deduped.items()
    }
    for pos, cands in deduped.items():
        log.info(f"[{pos}] 去重后保留 {len(cands)} 条")

    # ============ 阶段 C：评语留空（由钉钉 AI 字段在表内自动生成） ============
    flat: list[dict] = []
    for pos, cands in deduped.items():
        flat.extend(cands)
    for c in flat:
        c["ai_comment"] = ""
    log.info(f"评语留空 {len(flat)} 条，由钉钉 AI 字段在表内生成")

    # ============ 阶段 D：写 MySQL ============
    if flat:
        try:
            init_schema()
            upsert_candidates(flat)
        except Exception as e:
            log.error(f"MySQL 写入失败（继续，仅写 JSON）: {e}")

    # ============ 阶段 E：写 step2_scored.json ============
    out_file = output_dir / "step2_scored.json"
    with open(out_file, "w", encoding="utf-8") as f:
        json.dump(deduped, f, ensure_ascii=False, indent=2)
    log.info(f"✅ 写入 {out_file}")

    # 汇总
    summary = {pos: len(cands) for pos, cands in deduped.items()}
    log.info(f"==== 评分完成 ====\n{json.dumps(summary, ensure_ascii=False, indent=2)}")

    # 输出核验：钉钉表关键字段缺失率监控
    # 设计意图：userid/name 是关键字段（缺失影响去重和打招呼），缺失率高说明抓取/解析有问题
    # recent_position/work_years 缺失只影响钉钉表美观，不影响核心流程，改为警告不阻断
    HARD_CHECKS = {"name": 0.05, "userid": 0.05}  # 关键字段：超阈值则失败
    SOFT_CHECKS = {"recent_position": 0.30, "work_years": 0.30}  # 非关键字段：仅警告
    SMALL_SAMPLE = 5
    fail_msgs = []
    warn_msgs = []
    for pos, lst in deduped.items():
        if not lst:
            continue
        n = len(lst)
        for f, th in HARD_CHECKS.items():
            miss = sum(1 for c in lst if _is_empty(c.get(f)))
            if n <= SMALL_SAMPLE:
                if miss > 1:
                    fail_msgs.append(f"[{pos}] {f}缺{miss}/{n}(小样本，允许最多缺1个)")
            else:
                if miss / n > th:
                    fail_msgs.append(f"[{pos}] {f}缺{miss}/{n}({miss/n:.0%})>阈值{th:.0%}")
        for f, th in SOFT_CHECKS.items():
            miss = sum(1 for c in lst if _is_empty(c.get(f)))
            if n <= SMALL_SAMPLE:
                if miss > 1:
                    warn_msgs.append(f"[{pos}] {f}缺{miss}/{n}(小样本)")
            else:
                if miss / n > th:
                    warn_msgs.append(f"[{pos}] {f}缺{miss}/{n}({miss/n:.0%})>阈值{th:.0%}")
    if fail_msgs:
        log.error("❌ step2 关键字段核验未通过：")
        for m in fail_msgs:
            log.error(f"  - {m}")
        sys.exit(2)
    if warn_msgs:
        log.warning("⚠️ step2 非关键字段缺失率较高（仅警告，不阻断）：")
        for m in warn_msgs:
            log.warning(f"  - {m}")
    log.info("✅ step2 输出核验通过，可继续 step3")


if __name__ == "__main__":
    main()