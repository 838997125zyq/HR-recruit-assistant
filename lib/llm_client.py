"""LLM 客户端：50 字评语生成（钉钉AI 优先）"""
import asyncio
import sys
from pathlib import Path
from typing import Optional

# Bootstrap: 让 `python lib/llm_client.py` 也能找到 lib 包
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import httpx

from lib.config_loader import load_config
from lib.logger import setup_logger

log = setup_logger()


async def chat(prompt: str, system: str = "", max_retries: int = 3) -> str:
    """调 LLM，返回文本"""
    cfg = load_config()
    llm_cfg = cfg.get("llm", {})
    endpoint = llm_cfg.get("endpoint", "")
    api_key = llm_cfg.get("api_key", "")
    model = llm_cfg.get("model", "gpt-4o-mini")

    timeout = llm_cfg.get("timeout_seconds", 180)

    if not endpoint or not api_key:
        log.warning("LLM endpoint or api_key missing; return empty")
        return ""

    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system or "你是招聘助手。"},
            {"role": "user", "content": prompt},
        ],
        "temperature": llm_cfg.get("temperature", 0.2),
        "max_tokens": llm_cfg.get("max_tokens", 4096),
    }

    for attempt in range(max_retries):
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                resp = await client.post(endpoint, headers=headers, json=payload)
            if resp.status_code == 200:
                data = resp.json()
                choice = (data.get("choices") or [{}])[0]
                content = (choice.get("message") or {}).get("content") or ""
                content = content.strip()
                if not content:
                    finish = choice.get("finish_reason")
                    usage = data.get("usage")
                    log.warning(f"LLM 返回空 content: finish_reason={finish} usage={usage}")
                return content
            elif resp.status_code == 429:
                wait = 2 ** attempt * 10
                log.warning(f"LLM 429, sleeping {wait}s")
                await asyncio.sleep(wait)
            else:
                log.warning(f"LLM http {resp.status_code}: {resp.text[:500]}")
                await asyncio.sleep(2 ** attempt)
        except (httpx.HTTPError, KeyError, ValueError) as e:
            log.warning(f"LLM error attempt {attempt + 1}: {type(e).__name__}: {e!r}")
            await asyncio.sleep(2 ** attempt)
    return ""


async def generate_comment(
    name: str,
    position: str,
    jd_keywords: list[str],
    candidate: dict,
    scores: dict,
    target_chars: int = 50,
) -> str:
    """生成候选人 50 字评语（LLM 失败时模板拼接兜底）"""
    prompt = f"""请根据以下候选人信息生成 1 句约 {target_chars} 字的推荐评语（中文）。

岗位：{position}
JD 关键词：{'、'.join(jd_keywords)}

候选人：
- 姓名：{name}
- 年龄：{candidate.get('age', '?')}
- 学历：{candidate.get('education', '?')}
- 工作年限：{candidate.get('years', '?')}
- 最近职位：{candidate.get('recent_position', '?')}
- 期望薪资：{candidate.get('expected_salary_min', '?')}-{candidate.get('expected_salary_max', '?')}
- 距离公司：{candidate.get('distance_km', '?')}km
- 5 维评分：经验{scores.get('score_work_exp', 0)} + 学历{scores.get('score_edu', 0)} + 技能{scores.get('score_skills', 0)} + 薪资{scores.get('score_salary', 0)} + 距离{scores.get('score_distance', 0)} = 总分{sum(scores.values())}

要求：约 {target_chars} 字，1 句话，包含 1 个优势和 1 个潜在风险。直接给评语，不要前缀。"""

    text = await chat(prompt)
    if text:
        return text[:200]  # 截断到 200 字符

    # 模板拼接兜底
    yrs = candidate.get("years", "?")
    edu = candidate.get("education", "?")
    dist = candidate.get("distance_km", "?")
    pos = candidate.get("recent_position", "?")
    return f"{yrs}年{edu}经验，曾任{pos}，距公司{dist}km，与岗位匹配度可参考。"


async def generate_comments_batch(
    items: list[dict],
    concurrency: int = 5,
) -> list[str]:
    """并发生成多个评语"""
    sem = asyncio.Semaphore(concurrency)

    async def _one(item: dict) -> str:
        async with sem:
            return await generate_comment(
                name=item.get("name", ""),
                position=item.get("job_position", ""),
                jd_keywords=item.get("jd_keywords", []),
                candidate=item,
                scores={
                    "score_work_exp": item.get("score_work_exp", 0),
                    "score_edu": item.get("score_edu", 0),
                    "score_skills": item.get("score_skills", 0),
                    "score_salary": item.get("score_salary", 0),
                    "score_distance": item.get("score_distance", 0),
                },
            )

    tasks = [_one(item) for item in items]
    return await asyncio.gather(*tasks, return_exceptions=False)


if __name__ == "__main__":
    cfg = load_config()
    if cfg.get("llm", {}).get("api_key"):
        sample = {
            "name": "张三",
            "job_position": "抖音快手运营经理",
            "jd_keywords": ["抖音运营", "商品卡"],
            "age": 28, "education": "本科", "years": 5,
            "recent_position": "抖音运营主管", "expected_salary_min": 10000, "expected_salary_max": 15000,
            "distance_km": 8.0,
            "score_work_exp": 25, "score_edu": 12, "score_skills": 25, "score_salary": 20, "score_distance": 14,
        }
        text = asyncio.run(generate_comment(
            sample["name"], sample["job_position"], sample["jd_keywords"], sample,
            {k: sample[k] for k in ["score_work_exp", "score_edu", "score_skills", "score_salary", "score_distance"]},
        ))
        print("评语:", text)
    else:
        print("DINGTALK_AI_KEY 未配置，跳过实测")
