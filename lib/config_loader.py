"""配置加载器：合并 config.yaml + 51job_account.yaml + .env + config_local.yaml"""
import os
import re
from pathlib import Path
from typing import Any

import yaml
from dotenv import dotenv_values

# 在 load_config() 之前先注入加密凭证到 os.environ（仅 exe 运行时有意义）
try:
    from lib.secure_config import inject_env

    inject_env()
except Exception:
    pass


PROJECT_ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = PROJECT_ROOT / "config"


def _load_env(env_path: Path) -> dict[str, str]:
    if not env_path.exists():
        return {}
    return {k: v for k, v in dotenv_values(env_path).items() if v is not None}


def _resolve_env(value: Any, env: dict[str, str]) -> Any:
    """解析 ${VAR} 占位符（先查 .env 内容，再 fallback 到 os.environ）

    在 exe 模式下 .env 文件不存在，但 inject_env() 会把密文解密后写入 os.environ。
    """
    if isinstance(value, str):
        m = re.match(r"^\$\{(.+)\}$", value.strip())
        if m:
            key = m.group(1)
            return env.get(key) or os.environ.get(key) or ""
    return value


def _walk_resolve(node: Any, env: dict[str, str]) -> Any:
    if isinstance(node, dict):
        return {k: _walk_resolve(v, env) for k, v in node.items()}
    if isinstance(node, list):
        return [_walk_resolve(v, env) for v in node]
    return _resolve_env(node, env)


def load_config() -> dict:
    """加载并合并所有配置"""
    config_path = CONFIG_DIR / "config.yaml"
    account_path = CONFIG_DIR / "51job_account.yaml"
    env_path = CONFIG_DIR / ".env"

    cfg: dict = {}
    if config_path.exists():
        with open(config_path, "r", encoding="utf-8") as f:
            cfg = yaml.safe_load(f) or {}

    if account_path.exists():
        with open(account_path, "r", encoding="utf-8") as f:
            account = yaml.safe_load(f) or {}
        cfg["51job_account"] = account

    env = _load_env(env_path)
    resolved = _walk_resolve(cfg, env)

    # 加载本地覆盖配置（%APPDATA%/HR招聘助手/config_local.yaml）
    local_path = _find_local_config()
    if local_path and local_path.exists():
        with open(local_path, "r", encoding="utf-8") as f:
            local_cfg = yaml.safe_load(f) or {}
        _deep_merge(resolved, local_cfg)

    return resolved


def _find_local_config() -> Path | None:
    """查找用户本地覆盖配置"""
    app_data = os.environ.get("APPDATA")
    if not app_data:
        return None
    candidate = Path(app_data) / "HR招聘助手" / "config_local.yaml"
    return candidate if candidate.exists() else None


def _deep_merge(base: dict, overrides: dict):
    """递归合并 override 到 base"""
    for k, v in overrides.items():
        if k in base and isinstance(base[k], dict) and isinstance(v, dict):
            _deep_merge(base[k], v)
        else:
            base[k] = v


if __name__ == "__main__":
    print(load_config())
