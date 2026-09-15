"""Test with conn.query() (low-level) instead of cursor.execute()"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from lib.db import get_connection

# Check pymysql version and protocol details
import pymysql
print(f'pymysql version: {pymysql.__version__}')

# Try with conn.query() (lower-level)
cols = ['job_position', 'userid', 'name', 'sex', 'age', 'degree', 'school', 'major',
        'work_years', 'recent_company', 'recent_position', 'expect_salary',
        'expect_area', 'distance', 'tags', 'selected_tags', 'highlight',
        'resume_slicing', 'total_score', 'score_work_exp', 'score_edu',
        'score_skills', 'score_salary', 'score_distance', 'ai_comment']

# 1. Use string formatting (UNSAFE) to see what SQL is actually sent
placeholders_str = ', '.join(['%s'] * len(cols))
col_list = ', '.join(cols)
update_cols = ', '.join([f'{c}=VALUES({c})' for c in cols if c != 'userid'])
sql = f'INSERT INTO candidates ({col_list}) VALUES ({placeholders_str}) ON DUPLICATE KEY UPDATE {update_cols}'
print(f'SQL string length: {len(sql)}')

# 2. Manually substitute to see what would be sent
vals = ['test_pos', 'test_low_level', '测试', '未知', 47, '本科', '江汉大学', '广告学',
        27, '武汉笃朴', '运营总监', '10000-15000', '武汉', 9.1, None, [],
        '', '', 67, 25, 12, 0, 20, 10, '短评语']

# Substituting %s manually (what executemany does for multi-row)
import re
def escape(s):
    if s is None: return 'NULL'
    if isinstance(s, (int, float)): return str(s)
    if isinstance(s, list): return "'" + str(s).replace("'", "\\'") + "'"
    return "'" + str(s).replace("'", "\\'") + "'"

vals_str = [escape(v) for v in vals]
# Replace placeholders one by one
def manual_subst(sql, vals):
    out = sql
    for v in vals:
        out = re.sub(r'%s', v, out, count=1)
    return out

result = manual_subst(sql, vals_str)
print(f'\n=== Manually substituted SQL ===')
print(result)
print(f'\n=== End SQL ===\n')

# 3. Check what cursor._executed looks like
from pymysql.cursors import Cursor
original_execute = Cursor.execute
import logging
logging.basicConfig(level=logging.DEBUG)

with get_connection() as conn:
    with conn.cursor() as cur:
        try:
            # Use a smaller set
            sql_small = 'INSERT INTO candidates (userid, name) VALUES (%s, %s) ON DUPLICATE KEY UPDATE name=VALUES(name)'
            print('\n=== Testing small SQL (should work) ===')
            cur.execute(sql_small, ('test_xsmall', '小测试'))
            print('Small SQL OK')
            conn.rollback()

            # Test with 25 cols but actual real data
            print('\n=== Testing 25-col SQL ===')
            cur.execute(sql, tuple(vals))
            print('25-col SQL OK')
            conn.rollback()
        except Exception as e:
            print(f'Failed: {e}')
            conn.rollback()
