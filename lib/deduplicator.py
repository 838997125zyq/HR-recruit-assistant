"""userid 去重 + 评分最高归类 + 补员逻辑"""
from collections import defaultdict
from typing import Optional


def deduplicate_and_assign(
    candidates_by_position: dict[str, list[dict]],
    target_count: int = 50,
    score_key: str = "total_score",
) -> dict[str, list[dict]]:
    """userid 跨岗位去重 → 每 userid 保留评分最高岗位 → 每岗位筛前 N

    Args:
        candidates_by_position: {position: [{userid, total_score, ...}, ...]}
        target_count: 每岗位目标数（默认 50）

    Returns:
        {position: [top N candidates]}
    """
    # 1. 收集所有 (userid, position, total_score, candidate)
    all_records = []
    for position, candidates in candidates_by_position.items():
        for c in candidates:
            uid = c.get("userid") or c.get("fingerprint") or f"fp_{c.get('name')}_{c.get('work_history', [{}])[0].get('start', '')}"
            score = c.get(score_key, 0)
            all_records.append((uid, position, score, c))

    # 2. 按 userid 分组，每组按评分降序
    by_userid: dict[str, list[tuple]] = defaultdict(list)
    for uid, position, score, c in all_records:
        by_userid[uid].append((position, score, c))

    # 3. 每个 userid 只保留评分最高的岗位
    primary: dict[str, tuple[str, dict]] = {}
    for uid, items in by_userid.items():
        items.sort(key=lambda x: -x[1])
        primary[uid] = (items[0][0], items[0][2])

    # 4. 按岗位聚合
    by_position: dict[str, list[dict]] = defaultdict(list)
    for uid, (position, c) in primary.items():
        by_position[position].append(c)

    # 5. 补员：每岗位按评分筛前 target_count，不足则尝试从原始池中已被剔除的同岗位候选人补充
    result: dict[str, list[dict]] = {}
    for position, candidates in by_position.items():
        candidates.sort(key=lambda x: -x.get(score_key, 0))
        top = candidates[:target_count]

        # 补员：若不足，尝试拉同岗位原始池中"未被分配到其他岗位"的候选人
        if len(top) < target_count:
            # 计算"已在其他岗位"的 userid 集合（避免重复推）
            taken_userids: set[str] = set()
            for other_pos, other_top in result.items():
                for c in other_top:
                    uid = c.get("userid") or c.get("fingerprint")
                    if uid:
                        taken_userids.add(uid)
            # 已被剔除的（评分低但同岗位） + 未被他岗占用
            excluded = [
                c for c in candidates_by_position[position]
                if c not in top
                and (c.get("userid") or c.get("fingerprint") or "") not in taken_userids
            ]
            excluded.sort(key=lambda x: -x.get(score_key, 0))
            for c in excluded:
                if len(top) >= target_count:
                    break
                top.append(c)

        result[position] = top

    return result


def assign_to_position(candidates: list[dict], position: str) -> list[dict]:
    """为候选人打上 position 标签"""
    for c in candidates:
        c["job_position"] = position
    return candidates


def merge_positions(scored: dict[str, list[dict]]) -> list[dict]:
    """把 {position: [candidates]} 拍平为 [candidates]"""
    out = []
    for position, candidates in scored.items():
        for c in candidates:
            if "job_position" not in c:
                c["job_position"] = position
            out.append(c)
    return out


if __name__ == "__main__":
    # 简单自检
    cands = {
        "A": [
            {"userid": "u1", "total_score": 80, "name": "张三"},
            {"userid": "u2", "total_score": 70, "name": "李四"},
        ],
        "B": [
            {"userid": "u1", "total_score": 90, "name": "张三"},  # 与 A 重复，应归到 B
            {"userid": "u3", "total_score": 60, "name": "王五"},
        ],
    }
    result = deduplicate_and_assign(cands, target_count=10)
    assert len(result["A"]) == 1  # u2
    assert result["A"][0]["name"] == "李四"
    assert len(result["B"]) == 2  # u1, u3
    assert result["B"][0]["name"] == "张三"  # 张三归 B
    print("deduplicator.py ok")
