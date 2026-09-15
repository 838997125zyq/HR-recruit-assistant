"""Check max_allowed_packet"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from lib.db import get_connection

with get_connection() as conn:
    with conn.cursor() as cur:
        cur.execute('SHOW VARIABLES LIKE %s', ('max_allowed_packet',))
        r = cur.fetchone()
        print(f'max_allowed_packet: {r}')

        cur.execute('SELECT VERSION()')
        print(f'MySQL version: {cur.fetchone()}')

        # Try a 2-col insert + 25-col insert to see what changes
        cur.execute('INSERT INTO candidates (userid, name) VALUES (%s, %s)', ('test_aaa', '短测试'))
        print('2 cols OK')
        conn.rollback()
