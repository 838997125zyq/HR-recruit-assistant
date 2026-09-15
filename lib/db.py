"""MySQL 连接与 candidates 表操作"""
import json
import sys
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

# Bootstrap: 让 `python lib/db.py` 也能找到 lib 包
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pymysql
import yaml

from lib.config_loader import load_config
from lib.logger import setup_logger

log = setup_logger()

_CONFIG_CACHE: dict | None = None


def get_config() -> dict:
    global _CONFIG_CACHE
    if _CONFIG_CACHE is None:
        _CONFIG_CACHE = load_config()
    return _CONFIG_CACHE


@contextmanager
def get_connection(database: str | None = None) -> Iterator[pymysql.connections.Connection]:
    """获取 MySQL 连接（自动关闭）"""
    cfg = get_config()
    conn_cfg = {
        "host": cfg.get("sftp", {}).get("host", "127.0.0.1"),
        "port": 3306,
        "user": "root",
        "password": cfg.get("sftp", {}).get("password", ""),  # 复用 SFTP 密码（云服务器同源）
        "charset": "utf8mb4",
        "autocommit": False,
    }
    if database:
        conn_cfg["database"] = database
    elif cfg.get("database"):
        conn_cfg["database"] = cfg["database"]
    else:
        conn_cfg["database"] = "resume_crawler"

    conn = pymysql.connect(**conn_cfg)
    try:
        yield conn
    finally:
        conn.close()


def ensure_database_exists() -> None:
    """确保 resume_crawler 库存在"""
    cfg = get_config()
    with get_connection(database=None) as conn:
        with conn.cursor() as cur:
            cur.execute("CREATE DATABASE IF NOT EXISTS resume_crawler DEFAULT CHARACTER SET utf8mb4")
            conn.commit()
    log.info("✅ resume_crawler database ready")


def init_schema() -> None:
    """执行 DDL：userid 唯一约束 + 3 个新字段（已获用户授权）

    流程：
    1. 清理历史重复 userid（保留 id 较小的）
    2. 添加 userid 唯一索引
    3. 新增 3 个字段（resume_remote_path / dingtalk_record_id / dingtalk_status）
    """
    ensure_database_exists()
    with get_connection() as conn:
        with conn.cursor() as cur:
            # 0. 清理历史重复 userid（保留 id 较小的）
            cur.execute(
                """
                DELETE c1 FROM candidates c1
                INNER JOIN candidates c2
                WHERE c1.userid = c2.userid
                  AND c1.userid IS NOT NULL AND c1.userid != ''
                  AND c1.id > c2.id
                """
            )
            deleted = cur.rowcount
            if deleted > 0:
                log.info(f"🧹 清理 {deleted} 条历史重复 userid")
            else:
                log.info("ℹ️  无历史重复 userid")

            # 1. userid 唯一索引（若已存在则忽略）
            try:
                cur.execute("ALTER TABLE candidates ADD UNIQUE INDEX uniq_userid (userid)")
                log.info("✅ Added UNIQUE INDEX uniq_userid")
            except pymysql.err.OperationalError as e:
                if 1061 in (e.args[0],):
                    log.info("ℹ️  uniq_userid index already exists")
                else:
                    raise

            # 2. 新增字段（若已存在则忽略）
            for ddl, name in [
                (
                    "ALTER TABLE candidates ADD COLUMN resume_remote_path VARCHAR(500) DEFAULT NULL COMMENT '云服务器 PDF 路径'",
                    "resume_remote_path",
                ),
                (
                    "ALTER TABLE candidates ADD COLUMN dingtalk_record_id VARCHAR(100) DEFAULT NULL COMMENT '钉钉 AI 表格记录 ID'",
                    "dingtalk_record_id",
                ),
                (
                    "ALTER TABLE candidates ADD COLUMN dingtalk_status TINYINT DEFAULT 0 COMMENT '0=未推 / 1=已推 / 2=失败'",
                    "dingtalk_status",
                ),
                (
                    "ALTER TABLE candidates ADD COLUMN say_hi_status TINYINT DEFAULT 0 COMMENT '0=未打 / 1=已打 / 2=已沟通跳过 / 3=失败 / 4=点数耗尽'",
                    "say_hi_status",
                ),
                (
                    "ALTER TABLE candidates ADD COLUMN say_hi_at TIMESTAMP NULL DEFAULT NULL COMMENT '打招呼时间'",
                    "say_hi_at",
                ),
                (
                    "ALTER TABLE candidates ADD COLUMN score_qualification_match DECIMAL(5,1) DEFAULT NULL COMMENT '任职资格匹配分'",
                    "score_qualification_match",
                ),
                (
                    "ALTER TABLE candidates ADD COLUMN score_experience_match DECIMAL(5,1) DEFAULT NULL COMMENT '经验匹配分'",
                    "score_experience_match",
                ),
                (
                    "ALTER TABLE candidates ADD COLUMN score_skill_match DECIMAL(5,1) DEFAULT NULL COMMENT '技能匹配分'",
                    "score_skill_match",
                ),
                (
                    "ALTER TABLE candidates ADD COLUMN score_stability_risk DECIMAL(5,1) DEFAULT NULL COMMENT '稳定性风险分'",
                    "score_stability_risk",
                ),
                (
                    "ALTER TABLE candidates ADD COLUMN score_communication_priority DECIMAL(5,1) DEFAULT NULL COMMENT '沟通优先级分'",
                    "score_communication_priority",
                ),
            ]:
                try:
                    cur.execute(ddl)
                    log.info(f"✅ Added column {name}")
                except pymysql.err.OperationalError as e:
                    if 1060 in (e.args[0],):
                        log.info(f"ℹ️  column {name} already exists")
                    else:
                        raise
        conn.commit()
    log.info("✅ candidates table schema ready")


def upsert_candidates(records: list[dict]) -> int:
    """批量 upsert 候选人（INSERT ... ON DUPLICATE KEY UPDATE）

    字段映射：candidates 表 schema → dict key
    """
    if not records:
        return 0

    cols = [
        "job_position", "userid", "name", "sex", "age", "degree", "school", "major",
        "work_years", "recent_company", "recent_position", "expect_salary",
        "expect_area", "distance", "tags", "selected_tags", "highlight",
        "resume_slicing", "total_score", "score_work_exp", "score_edu",
        "score_skills", "score_salary", "score_distance", "ai_comment",
        "score_qualification_match", "score_experience_match", "score_skill_match",
        "score_stability_risk", "score_communication_priority",
    ]
    placeholders = ", ".join(["%s"] * len(cols))
    col_list = ", ".join(cols)
    update_cols = ", ".join([f"{c}=VALUES({c})" for c in cols if c != "userid"])
    sql = f"INSERT INTO candidates ({col_list}) VALUES ({placeholders}) ON DUPLICATE KEY UPDATE {update_cols}"

    rows = []
    for r in records:
        row = []
        for c in cols:
            v = r.get(c)
            # JSON 列：list/dict → JSON 字符串
            if c == "tags" and isinstance(v, (list, dict)):
                v = json.dumps(v, ensure_ascii=False)
            # VARCHAR/TEXT 列：list/dict → JSON 字符串（pymysql 不会自动转 list）
            elif isinstance(v, list):
                v = json.dumps(v, ensure_ascii=False)
            elif isinstance(v, dict):
                v = json.dumps(v, ensure_ascii=False)
            row.append(v)
        rows.append(tuple(row))

    with get_connection() as conn:
        with conn.cursor() as cur:
            # 不用 executemany：pymysql 2.2.x 的 executemany + ON DUPLICATE KEY UPDATE 有 bug
            for row in rows:
                cur.execute(sql, row)
        conn.commit()
    log.info(f"✅ Upserted {len(rows)} candidate records")
    return len(rows)


def update_remote_path(userid: str, remote_path: str) -> None:
    """更新单条候选人的 resume_remote_path"""
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE candidates SET resume_remote_path=%s WHERE userid=%s",
                (remote_path, userid),
            )
        conn.commit()


def update_dingtalk_status(userid: str, record_id: str, status: int) -> None:
    """更新单条候选人的钉钉状态"""
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE candidates SET dingtalk_record_id=%s, dingtalk_status=%s WHERE userid=%s",
                (record_id, status, userid),
            )
        conn.commit()


def update_say_hi_status(userid: str, status: int, at_time=None) -> None:
    """更新单条候选人的打招呼状态

    status: 0=未打 / 1=已打 / 2=已沟通跳过 / 3=失败 / 4=点数耗尽
    at_time: datetime 对象或 None；若 status==1 必须传时间
    """
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE candidates SET say_hi_status=%s, say_hi_at=%s WHERE userid=%s",
                (status, at_time, userid),
            )
        conn.commit()


def fetch_pushed_to_dingtalk() -> list[dict]:
    """拉取所有已推到钉钉的候选人（dingtalk_status=1），用于 step6 打招呼

    返回字段：userid / name / job_position / dingtalk_record_id / say_hi_status / recent_position
    按 job_position + total_score DESC 排序
    """
    with get_connection() as conn:
        with conn.cursor(pymysql.cursors.DictCursor) as cur:
            cur.execute(
                """
                SELECT userid, name, job_position, dingtalk_record_id,
                       say_hi_status, say_hi_at, total_score, recent_position, created_at
                FROM candidates
                WHERE dingtalk_status=1
                  AND userid IS NOT NULL AND userid != ''
                ORDER BY job_position, total_score DESC
                """
            )
            return cur.fetchall()


def fetch_already_contacted_userids() -> set[str]:
    """获取所有已打过招呼/已沟通的 userid 集合，供 Step2 过滤用

    用于 Step2 在评分前过滤掉已被 Step6 处理过的候选人，
    避免重复抓取、评分、上传到钉钉。
    """
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT userid FROM candidates WHERE say_hi_status IN (1,2) AND userid IS NOT NULL AND userid != ''"
            )
            return {row[0] for row in cur.fetchall()}


def fetch_by_position(position: str) -> list[dict]:
    """按岗位拉候选人（用于验证）"""
    with get_connection() as conn:
        with conn.cursor(pymysql.cursors.DictCursor) as cur:
            cur.execute(
                "SELECT * FROM candidates WHERE job_position=%s ORDER BY total_score DESC",
                (position,),
            )
            return cur.fetchall()


if __name__ == "__main__":
    init_schema()
