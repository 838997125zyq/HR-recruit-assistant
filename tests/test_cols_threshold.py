"""Find the column count threshold that triggers the error"""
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
c = flat[0]

# Test progressively larger col counts
for n_cols in [4, 8, 12, 16, 20, 25]:
    cols = ['userid', 'name', 'job_position', 'ai_comment', 'total_score',
            'score_work_exp', 'score_edu', 'score_skills', 'score_salary', 'score_distance',
            'work_years', 'recent_company', 'recent_position', 'expect_salary', 'expect_area',
            'distance', 'degree', 'school', 'major', 'sex', 'age', 'tags', 'selected_tags', 'highlight', 'resume_slicing'][:n_cols]
    placeholders = ', '.join(['%s'] * len(cols))
    col_list = ', '.join(cols)
    # Just update name for simplicity
    update_clause = 'name=VALUES(name)'
    sql = f'INSERT INTO candidates ({col_list}) VALUES ({placeholders}) ON DUPLICATE KEY UPDATE {update_clause}'

    row = [c.get(col) for col in cols]
    if 'tags' in cols:
        idx = cols.index('tags')
        if isinstance(row[idx], (list, dict)):
            row[idx] = json.dumps(row[idx], ensure_ascii=False)

    with get_connection() as conn:
        with conn.cursor() as cur:
            try:
                cur.execute(sql, tuple(row))
                print(f'n_cols={n_cols}: OK')
                conn.rollback()
            except Exception as e:
                print(f'n_cols={n_cols}: FAILED - {str(e)[:150]}')
                conn.rollback()
