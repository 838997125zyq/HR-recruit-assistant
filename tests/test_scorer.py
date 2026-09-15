"""test_scorer.py: 5 维评分函数测试"""
# -*- coding: utf-8 -*-
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from lib.scorer import (
    score_distance,
    score_edu,
    score_salary,
    score_skills,
    score_work_exp,
    total_score,
)


def test_distance():
    assert score_distance(1.5) == 15
    assert score_distance(5) >= 10
    assert score_distance(15) <= 10
    assert score_distance(50) == 0
    assert score_distance(None) == 0
    assert score_distance(-1) == 0


def test_work_exp():
    assert score_work_exp(5, 2) == 25
    assert score_work_exp(2, 2) == 25
    assert score_work_exp(1, 2) == 15
    assert score_work_exp(0, 2) == 8
    assert score_work_exp(None, 2) == 8


def test_edu():
    assert score_edu("本科") == 12
    assert score_edu("硕士") == 15
    assert score_edu("博士") == 15
    assert score_edu("大专") == 8
    assert score_edu("高中") == 3
    assert score_edu("") == 0
    assert score_edu(None) == 0


def test_salary():
    # 期望薪资在区间内
    assert score_salary(8000, 10000, 6000, 15000) == 20
    # 偏离 20%
    assert score_salary(17000, 19000, 6000, 15000) == 14
    # 偏离 50%
    assert score_salary(20000, 25000, 6000, 15000) == 6
    # 缺失
    assert score_salary(None, None, 6000, 15000) == 6


def test_skills():
    jd = ["抖音运营", "商品卡"]
    c = {"recent_position": "抖音运营经理"}
    s = score_skills(jd, c)
    assert s >= 12  # 1/2 匹配 = 12-13
    c2 = {"recent_position": "完全不相关", "expected_function": "商品卡运营"}
    s2 = score_skills(jd, c2)
    assert s2 >= 12
    c3 = {"recent_position": "快递员"}
    s3 = score_skills(jd, c3)
    assert s3 == 0


def test_total_score():
    c = {
        "distance_km": 5,
        "years": 5,
        "education": "本科",
        "expected_salary_min": 8000,
        "expected_salary_max": 10000,
        "recent_position": "电商运营",
    }
    result = total_score(c, ["电商运营"], work_years_min=2, salary_range=(6000, 15000))
    assert "score_work_exp" in result
    assert "score_edu" in result
    assert "score_skills" in result
    assert "score_salary" in result
    assert "score_distance" in result
    assert result["score_work_exp"] == 25
    assert result["score_edu"] == 12
    assert result["score_salary"] == 20
    assert sum(result.values()) > 80


if __name__ == "__main__":
    test_distance()
    test_work_exp()
    test_edu()
    test_salary()
    test_skills()
    test_total_score()
    print("✅ test_scorer.py: 全部通过")