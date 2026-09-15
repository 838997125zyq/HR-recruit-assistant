"""Test if specific column causes the issue (e.g., tags=None or list [])"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from lib.db import get_connection

# Test with all 25 columns
cols = ['job_position', 'userid', 'name', 'sex', 'age', 'degree', 'school', 'major',
        'work_years', 'recent_company', 'recent_position', 'expect_salary',
        'expect_area', 'distance', 'tags', 'selected_tags', 'highlight',
        'resume_slicing', 'total_score', 'score_work_exp', 'score_edu',
        'score_skills', 'score_salary', 'score_distance', 'ai_comment']

# Drop different columns and try
for skip_col in [None, 'tags', 'selected_tags', 'highlight', 'resume_slicing', 'ai_comment', 'distance', 'work_years']:
    if skip_col:
        test_cols = [c for c in cols if c != skip_col]
    else:
        test_cols = cols
    placeholders = ', '.join(['%s'] * len(test_cols))
    col_list = ', '.join(test_cols)
    update_cols = ', '.join([f'{c}=VALUES({c})' for c in test_cols if c != 'userid'])
    sql = f'INSERT INTO candidates ({col_list}) VALUES ({placeholders}) ON DUPLICATE KEY UPDATE {update_cols}'

    vals = []
    for c in test_cols:
        if c == 'job_position': vals.append('test_pos')
        elif c == 'userid': vals.append('test_uid_skip_' + (skip_col or 'none'))
        elif c == 'name': vals.append('测试')
        elif c == 'tags': vals.append(None)  # None for JSON
        elif c == 'selected_tags': vals.append([])
        else: vals.append('x')

    with get_connection() as conn:
        with conn.cursor() as cur:
            try:
                cur.execute(sql, tuple(vals))
                print(f'skip={skip_col} (n={len(test_cols)}): OK')
                conn.rollback()
            except Exception as e:
                msg = str(e)
                # Strip the multi-row noise
                if 'near' in msg:
                    near_idx = msg.index('near')
                    print(f'skip={skip_col} (n={len(test_cols)}): FAILED near {msg[near_idx:near_idx+150]}')
                else:
                    print(f'skip={skip_col} (n={len(test_cols)}): FAILED {msg[:150]}')
                conn.rollback()
