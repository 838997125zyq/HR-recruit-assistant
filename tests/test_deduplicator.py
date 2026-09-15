"""test_deduplicator.py: userid 去重 + 评分最高归岗"""
# -*- coding: utf-8 -*-
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from lib.deduplicator import deduplicate_and_assign, merge_positions


def test_no_duplicate():
    cands = {
        "A": [
            {"userid": "u1", "total_score": 80, "name": "张三"},
            {"userid": "u2", "total_score": 70, "name": "李四"},
        ],
        "B": [
            {"userid": "u1", "total_score": 90, "name": "张三"},  # 与 A 重复
            {"userid": "u3", "total_score": 60, "name": "王五"},
        ],
    }
    result = deduplicate_and_assign(cands, target_count=10)
    # u1 归 B（评分高），所以 A 没有 u1
    assert len(result["A"]) == 1
    assert result["A"][0]["userid"] == "u2"
    # B 有 u1 和 u3
    assert len(result["B"]) == 2
    userids_b = {c["userid"] for c in result["B"]}
    assert "u1" in userids_b and "u3" in userids_b


def test_target_count_truncation():
    cands = {
        "A": [
            {"userid": f"u{i}", "total_score": 100 - i, "name": f"用户{i}"}
            for i in range(20)
        ],
    }
    result = deduplicate_and_assign(cands, target_count=10)
    assert len(result["A"]) == 10
    # 评分最高的前 10
    assert result["A"][0]["userid"] == "u0"
    assert result["A"][-1]["userid"] == "u9"


def test_shortage_fill():
    """不足 target_count 时从原始池补充"""
    cands = {
        "A": [
            {"userid": f"u{i}", "total_score": 100 - i, "name": f"用户{i}"}
            for i in range(3)
        ],
    }
    result = deduplicate_and_assign(cands, target_count=5)
    # 候选数 < 目标数，全部保留
    assert len(result["A"]) == 3


def test_merge_positions():
    scored = {
        "A": [{"userid": "u1", "name": "张三"}],
        "B": [{"userid": "u2", "name": "李四"}, {"userid": "u3", "name": "王五"}],
    }
    flat = merge_positions(scored)
    assert len(flat) == 3
    userids = {c["userid"] for c in flat}
    assert userids == {"u1", "u2", "u3"}


def test_no_userid_uses_fingerprint():
    """无 userid 时用 fingerprint 去重"""
    cands = {
        "A": [
            {"fingerprint": "fp1", "total_score": 80, "name": "张三"},
            {"fingerprint": "fp2", "total_score": 70, "name": "李四"},
        ],
        "B": [
            {"fingerprint": "fp1", "total_score": 90, "name": "张三"},
        ],
    }
    result = deduplicate_and_assign(cands, target_count=10)
    assert len(result["A"]) == 1
    assert len(result["B"]) == 1


if __name__ == "__main__":
    test_no_duplicate()
    test_target_count_truncation()
    test_shortage_fill()
    test_merge_positions()
    test_no_userid_uses_fingerprint()
    print("✅ test_deduplicator.py: 全部通过")