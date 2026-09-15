"""字段归一化（移植自 resume-filter-extension/src/content/sites/ehire51job/normalize.ts）"""
import re
from typing import Optional


# ============ 学历 ============

_EDU_ORDER = ["高中", "中专", "大专", "本科", "硕士", "博士"]


def normalize_education(text: Optional[str]) -> str:
    if not text:
        return ""
    s = str(text).strip()
    # 包含关系
    if "博士" in s:
        return "博士"
    if "硕士" in s or "研究生" in s:
        return "硕士"
    if "本科" in s:
        return "本科"
    if "大专" in s or "专科" in s:
        return "大专"
    if "中专" in s or "中技" in s:
        return "中专"
    if "高中" in s:
        return "高中"
    return s


# ============ 工作年限 ============

def normalize_years(text: Optional[str]) -> Optional[int]:
    """把工作年限文本转为整数（年）

    支持：'2年6个月' '1年以上' '3个月' '应届' '10年' '15年以上'
    """
    if text is None or text == "":
        return None
    s = str(text).strip()
    if "应届" in s:
        return 0
    # 优先匹配 N年M个月
    m = re.match(r"(\d+)\s*年\s*(\d+)?\s*个?月?", s)
    if m:
        years = int(m.group(1))
        months = int(m.group(2)) if m.group(2) else 0
        if months >= 6:
            years += 1
        return years
    # 仅 N年
    m = re.match(r"(\d+)\s*年", s)
    if m:
        return int(m.group(1))
    # 仅 N个月
    m = re.match(r"(\d+)\s*个?月", s)
    if m:
        months = int(m.group(1))
        return 1 if months >= 6 else 0
    return None


# ============ 薪资 ============

def normalize_salary(text: Optional[str]) -> tuple[Optional[int], Optional[int]]:
    """把薪资文本转为 (min, max) 元/月

    支持：'6千-1万/月' '6K-10K' '1万-2万' '10000-20000' '7-8千/月'
    """
    if not text:
        return (None, None)
    s = str(text).strip()
    # 'X千-Y万/月'  'X万-Y万'  'X千-Y千'  'X-Y千'  → 必须分别捕获两个数字+单位
    # 模式: (N+单位)(分隔符)(N+单位)
    pattern = r"(\d+(?:\.\d+)?)\s*([万千Kk]?)\s*[-—–~至到]\s*(\d+(?:\.\d+)?)\s*([万千Kk]?)(?:\/月)?"
    m = re.search(pattern, s)
    if m:
        def _to_yuan(num: str, unit: str, full: str) -> int:
            v = float(num)
            u = (unit or "").lower()
            if u == "万":
                return int(v * 10000)
            if u in ("千", "k"):
                return int(v * 1000)
            # 缺单位：s 中有"万"按万，否则按千（51job 卡片多见 7-8千/月）
            if "万" in full:
                return int(v * 10000)
            if "千" in full or "K" in full or "k" in full:
                return int(v * 1000)
            return int(v)
        lo = _to_yuan(m.group(1), m.group(2), s)
        hi = _to_yuan(m.group(3), m.group(4), s)
        return (min(lo, hi), max(lo, hi))
    # 'X千/月' 'X万/月' 'XK' 单值
    m = re.search(r"(\d+(?:\.\d+)?)\s*([万千Kk])(?:\/月)?", s)
    if m:
        v = float(m.group(1))
        mult = 10000 if m.group(2) == "万" else 1000
        return (int(v * mult), int(v * mult))
    # 纯数字范围 '10000-20000'
    m = re.search(r"(\d{4,})\s*[-—–~至到]\s*(\d{4,})", s)
    if m:
        return (int(m.group(1)), int(m.group(2)))
    return (None, None)


# ============ 日期 ============

def normalize_date(text: Optional[str]) -> str:
    if not text:
        return ""
    s = str(text).strip()
    m = re.match(r"(\d{4})[.\-/年](\d{1,2})", s)
    if m:
        return f"{m.group(1)}-{int(m.group(2)):02d}"
    return s


# ============ 距离 ============

def normalize_distance(text: Optional[str]) -> Optional[float]:
    """从 '(距离:16.5公里)' 提取 km"""
    if not text:
        return None
    s = str(text)
    m = re.search(r"距离[:：]\s*(\d+(?:\.\d+)?)", s)
    if m:
        return float(m.group(1))
    m = re.search(r"(\d+(?:\.\d+)?)\s*公?里", s)
    if m:
        return float(m.group(1))
    return None


# ============ 姓名（去脱敏） ============

def normalize_name(text: Optional[str]) -> str:
    if not text:
        return ""
    s = str(text).strip()
    # '许*亮' '许*'  → 保留前字
    if "*" in s:
        return s.replace("*", "")
    return s


if __name__ == "__main__":
    # 简单自检
    assert normalize_education("本科及以上") == "本科"
    assert normalize_education("研究生") == "硕士"
    assert normalize_years("2年6个月") == 3
    assert normalize_years("10年") == 10
    assert normalize_years("应届") == 0
    assert normalize_salary("6千-1万/月") == (6000, 10000)
    assert normalize_salary("1万-2万") == (10000, 20000)
    assert normalize_date("2023.09") == "2023-09"
    assert normalize_distance("（距离:16.5公里）") == 16.5
    assert normalize_name("许*亮") == "许亮"
    print("normalizer.py ok")
