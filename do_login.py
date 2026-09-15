"""仅登录 51job，保存 storage_state"""
import asyncio
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from lib.login import login_51job
from lib.config_loader import load_config

async def main():
    cfg = load_config()
    phone = cfg.get("51job_account", {}).get("phone", "13800000000")
    ok = await login_51job(phone, "D:/resume-crawler/storage_state.json")
    if ok:
        print("登录成功，storage_state 已保存")
    else:
        print("登录失败")

asyncio.run(main())