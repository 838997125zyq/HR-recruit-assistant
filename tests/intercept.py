"""Intercept what pymysql is actually sending"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from lib.db import get_connection
from pymysql.cursors import Cursor

# Monkey-patch to log what mogrify returns
orig_mogrify = Cursor.mogrify
def logged_mogrify(self, query, args=None):
    result = orig_mogrify(self, query, args)
    print(f'=== Mogrified query (len={len(result)}) ===')
    print(result)
    print('=== End ===')
    return result
Cursor.mogrify = logged_mogrify

cols = ['job_position', 'userid', 'name', 'sex', 'age', 'degree', 'school', 'major',
        'work_years', 'recent_company', 'recent_position', 'expect_salary',
        'expect_area', 'distance', 'tags', 'selected_tags', 'highlight',
        'resume_slicing', 'total_score', 'score_work_exp', 'score_edu',
        'score_skills', 'score_salary', 'score_distance', 'ai_comment']

placeholders = ', '.join(['%s'] * len(cols))
col_list = ', '.join(cols)
update_cols = ', '.join([f'{c}=VALUES({c})' for c in cols if c != 'userid'])
sql = f'INSERT INTO candidates ({col_list}) VALUES ({placeholders}) ON DUPLICATE KEY UPDATE {update_cols}'

vals = ['test_pos', 'test_intercept', '测试', '未知', 47, '本科', '江汉大学', '广告学',
        27, '武汉笃朴', '运营总监', '10000-15000', '武汉', 9.1, None, [],
        '', '', 67, 25, 12, 0, 20, 10, '短评语']

with get_connection() as conn:
    with conn.cursor() as cur:
        try:
            cur.execute(sql, tuple(vals))
            print('OK')
            conn.rollback()
        except Exception as e:
            print(f'Failed: {e}')
            conn.rollback()
