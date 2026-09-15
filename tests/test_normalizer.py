"""test_normalizer.py: 字段归一化测试"""
# -*- coding: utf-8 -*-
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from lib.normalizer import (
    normalize_date,
    normalize_distance,
    normalize_education,
    normalize_name,
    normalize_salary,
    normalize_years,
)


def test_education():
    assert normalize_education("本科及以上") == "本科"
    assert normalize_education("研究生") == "硕士"
    assert normalize_education("博士生") == "博士"
    assert normalize_education("大专") == "大专"
    assert normalize_education("中专") == "中专"
    assert normalize_education("高中") == "高中"
    assert normalize_education("") == ""
    assert normalize_education(None) == ""


def test_years():
    assert normalize_years("2年6个月") == 3
    assert normalize_years("10年") == 10
    assert normalize_years("应届") == 0
    assert normalize_years("1年以上") == 1
    assert normalize_years("") is None
    assert normalize_years(None) is None


def test_salary():
    assert normalize_salary("6千-1万/月") == (6000, 10000)
    assert normalize_salary("1万-2万") == (10000, 20000)
    assert normalize_salary("7-8千/月") == (7000, 8000)
    assert normalize_salary("面议") == (None, None)
    assert normalize_salary("") == (None, None)


def test_date():
    assert normalize_date("2023.09") == "2023-09"
    assert normalize_date("2023年9月") == "2023-09"
    assert normalize_date("2023-09") == "2023-09"
    assert normalize_date("2023/09") == "2023-09"
    assert normalize_date("至今") == "至今"
    assert normalize_date("") == ""


def test_distance():
    assert normalize_distance("（距离:16.5公里）") == 16.5
    assert normalize_distance("距离:10公里") == 10.0
    assert normalize_distance("") is None
    assert normalize_distance(None) is None


def test_name():
    assert normalize_name("许*亮") == "许亮"
    assert normalize_name("张三") == "张三"
    assert normalize_name("") == ""


if __name__ == "__main__":
    test_education()
    test_years()
    test_salary()
    test_date()
    test_distance()
    test_name()
    print("✅ test_normalizer.py: 全部通过")