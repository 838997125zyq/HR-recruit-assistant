"""Debug: dump actual SQL the upsert is generating"""
import json
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pymysql
from lib.config_loader import load_config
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

print('=== SQL ===')
print(sql)
print(f'\n=== Number of placeholders: {sql.count("%s")} ===')

# Build the first row
c = flat[0]
row = []
for cn in cols:
    v = c.get(cn)
    if cn == 'tags' and isinstance(v, (list, dict)):
        v = json.dumps(v, ensure_ascii=False)
    row.append(v)
print(f'\n=== First row tuple ({len(row)} items) ===')
for cn, cv in zip(cols, row):
    print(f'  {cn:20s} = {type(cv).__name__:10s} {cv!r}')
