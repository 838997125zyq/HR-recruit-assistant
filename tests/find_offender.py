"""Find the exact column that triggers the error"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from lib.db import get_connection

# Try with progressively removing columns from the end
base_cols = ['job_position', 'userid', 'name', 'sex', 'age', 'degree', 'school', 'major',
             'work_years', 'recent_company', 'recent_position', 'expect_salary',
             'expect_area', 'distance', 'tags', 'selected_tags', 'highlight',
             'resume_slicing', 'total_score', 'score_work_exp', 'score_edu',
             'score_skills', 'score_salary', 'score_distance', 'ai_comment']
base_values = ['test_pos', 'test_uid_yyy', '测试', '未知', 47, '本科', '江汉大学', '广告学', 27,
               '武汉笃朴', '运营总监', '10000-15000', '武汉', 9.1, None, [], '', '', 67, 25, 12, 0, 20, 10,
               '27年本科经验，曾任运营总监，距公司9.1km']

# Try removing last N columns
for remove_n in range(0, 6):
    cols = base_cols[:25-remove_n]
    values = base_values[:25-remove_n]
    placeholders = ', '.join(['%s'] * len(cols))
    col_list = ', '.join(cols)
    update_cols = ', '.join([f'{col}=VALUES({col})' for col in cols if col != 'userid'])
    sql = f'INSERT INTO candidates ({col_list}) VALUES ({placeholders}) ON DUPLICATE KEY UPDATE {update_cols}'

    with get_connection() as conn:
        with conn.cursor() as cur:
            try:
                cur.execute(sql, tuple(values))
                print(f'remove_n={remove_n} (n_cols={25-remove_n}): OK')
                conn.rollback()
            except Exception as e:
                print(f'remove_n={remove_n} (n_cols={25-remove_n}): FAILED - {str(e)[:200]}')
                conn.rollback()
