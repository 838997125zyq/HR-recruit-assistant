"""Debug: find which row in step2_scored.json fails the upsert SQL"""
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

bad_chars = "'\"\\"

with get_connection() as conn:
    with conn.cursor() as cur:
        for i, c in enumerate(flat):
            row = []
            for cn in cols:
                v = c.get(cn)
                if cn == 'tags' and isinstance(v, (list, dict)):
                    v = json.dumps(v, ensure_ascii=False)
                row.append(v)
            placeholders = ', '.join(['%s'] * len(cols))
            col_list = ', '.join(cols)
            update_cols = ', '.join([f'{col}=VALUES({col})' for col in cols if col != 'userid'])
            sql = f'INSERT INTO candidates ({col_list}) VALUES ({placeholders}) ON DUPLICATE KEY UPDATE {update_cols}'
            try:
                cur.execute(sql, tuple(row))
            except Exception as e:
                print(f'Row {i} failed: name={c.get("name")}, pos={c.get("job_position")}')
                print(f'  Error: {e}')
                # Print the row contents
                for cn, cv in zip(cols, row):
                    if isinstance(cv, str):
                        has_quote = any(ch in cv for ch in bad_chars)
                        marker = '   <-- QUOTE' if has_quote else ''
                        print(f'    {cn:20s} = {cv!r}{marker}')
                conn.rollback()
                sys.exit(1)
        conn.rollback()
        print(f'All {len(flat)} rows parsed OK')
