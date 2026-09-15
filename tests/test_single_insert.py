"""Test inserting a single row with the full 25-column SQL"""
import json
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from lib.db import get_connection

with open(r'D:\简历信息\pipeline\2026-06-15\step2_scored.json', encoding='utf-8') as f:
    data = json.load(f)

flat = []
for pos, cands in data.items():
    for c in cands:
        flat.append(c)

cols = [
    'job_position', 'userid', 'name', 'sex', 'age', 'degree', 'school', 'major',
    'work_years', 'recent_company', 'recent_position', 'expect_salary',
    'expect_area', 'distance', 'tags', 'selected_tags', 'highlight',
    'resume_slicing', 'total_score', 'score_work_exp', 'score_edu',
    'score_skills', 'score_salary', 'score_distance', 'ai_comment',
]

placeholders = ', '.join(['%s'] * len(cols))
col_list = ', '.join(cols)
update_cols = ', '.join([f'{col}=VALUES({col})' for col in cols if col != 'userid'])
sql = f'INSERT INTO candidates ({col_list}) VALUES ({placeholders}) ON DUPLICATE KEY UPDATE {update_cols}'

print(f'SQL placeholders: {sql.count("%s")}')

# Build first row
c = flat[0]
row = []
for cn in cols:
    v = c.get(cn)
    if cn == 'tags' and isinstance(v, (list, dict)):
        v = json.dumps(v, ensure_ascii=False)
    row.append(v)

print(f'Row len: {len(row)}')

with get_connection() as conn:
    with conn.cursor() as cur:
        try:
            cur.execute(sql, tuple(row))
            print('Single execute with 25 columns OK')
            conn.rollback()
        except Exception as e:
            print(f'Failed: {e}')
            conn.rollback()
