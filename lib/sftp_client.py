"""SFTP 客户端：上传 PDF 到云服务器"""
import os
import sys
import time
from pathlib import Path
from typing import Optional

# Bootstrap: 让 `python lib/sftp_client.py` 也能找到 lib 包
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import paramiko

from lib.config_loader import load_config
from lib.logger import setup_logger

log = setup_logger()


class SFTPClient:
    def __init__(self):
        cfg = load_config()
        sftp_cfg = cfg.get("sftp", {})
        self.host = sftp_cfg["host"]
        self.port = sftp_cfg.get("port", 22)
        self.user = sftp_cfg["user"]
        self.password = sftp_cfg.get("password", "")
        self.remote_dir = sftp_cfg.get("remote_dir", "/data/resumes")
        self._client: Optional[paramiko.SSHClient] = None
        self._sftp: Optional[paramiko.SFTPClient] = None

    def __enter__(self) -> "SFTPClient":
        self.connect()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()

    def connect(self, max_retries: int = 5, retry_interval: float = 3.0) -> None:
        """SSH 连接（带重试，抵御 sshd MaxStartups 并发限制导致的 kex 超时）

        云服务器的 22 端口可能被外部 IP 扫描，sshd MaxStartups 10:30:100
        在并发未认证连接 >10 时随机丢弃新连接，表现为 kex_exchange_identification
        超时。LoginGraceTime 默认 2 分钟，扫描连接占槽位时间长。

        客户端修复策略：
        1. timeout/banner_timeout/auth_timeout 全部 30 秒（默认 15 秒太短）
        2. connect() 后检查 transport.is_active() 再 open_sftp()，
           避免 paramiko 4.0.0 在 Windows 上的 "No existing session" 错误
           （transport 层没建好就 open_sftp 会抛这个错）
        3. 5 次重试，间隔 3 秒
        """
        last_err: Optional[Exception] = None
        for attempt in range(1, max_retries + 1):
            try:
                self._client = paramiko.SSHClient()
                self._client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
                self._client.connect(
                    hostname=self.host,
                    port=self.port,
                    username=self.user,
                    password=self.password,
                    timeout=30,
                    banner_timeout=30,
                    auth_timeout=30,
                )
                # 关键：检查 transport 是否真的 active，再 open_sftp
                # paramiko 4.0.0 在 Windows 上 connect() 可能不抛异常但 transport 没建好，
                # 这时 open_sftp() 会抛 "No existing session"
                transport = self._client.get_transport()
                if transport is None or not transport.is_active():
                    active = transport.is_active() if transport else False
                    raise RuntimeError(
                        f"SSH transport 未建立成功 (transport={transport is not None}, active={active})"
                    )
                self._sftp = self._client.open_sftp()
                log.info(
                    f"✅ SSH connected to {self.user}@{self.host}:{self.port}"
                    f" (attempt {attempt}/{max_retries})"
                )
                return
            except Exception as e:
                last_err = e
                log.warning(
                    f"SSH 连接第 {attempt}/{max_retries} 次失败: "
                    f"{type(e).__name__} {str(e)[:150]}"
                )
                if self._client:
                    try:
                        self._client.close()
                    except Exception:
                        pass
                    self._client = None
                if attempt < max_retries:
                    time.sleep(retry_interval)
        raise RuntimeError(
            f"SSH 连接 {max_retries} 次重试均失败: {type(last_err).__name__ if last_err else 'unknown'} "
            f"{str(last_err)[:200] if last_err else ''}"
        )

    def close(self) -> None:
        if self._sftp:
            self._sftp.close()
        if self._client:
            self._client.close()

    def ensure_remote_dir(self) -> None:
        """确保远端目录存在"""
        if not self._sftp:
            raise RuntimeError("SFTP not connected")
        try:
            self._sftp.stat(self.remote_dir)
        except IOError:
            log.info(f"Creating remote dir {self.remote_dir}")
            self._client.exec_command(f"mkdir -p {self.remote_dir}")

    def upload(self, local_path: str | Path, remote_filename: Optional[str] = None) -> str:
        """上传单个文件，返回远端路径；存在且大小一致则跳过"""
        local_path = Path(local_path)
        if not local_path.exists():
            raise FileNotFoundError(local_path)

        remote_filename = remote_filename or local_path.name
        remote_path = f"{self.remote_dir.rstrip('/')}/{remote_filename}"

        # 断点续传：检查远端
        try:
            remote_stat = self._sftp.stat(remote_path)
            if remote_stat.st_size == local_path.stat().st_size:
                log.debug(f"Skip (exists): {remote_path}")
                return remote_path
        except IOError:
            pass

        self._sftp.put(str(local_path), remote_path)
        log.info(f"✅ Uploaded {local_path.name} -> {remote_path}")
        return remote_path

    def run_command(self, cmd: str) -> tuple[str, str, int]:
        """执行远程命令"""
        if not self._client:
            raise RuntimeError("SSH not connected")
        stdin, stdout, stderr = self._client.exec_command(cmd, timeout=60)
        out = stdout.read().decode("utf-8", errors="replace")
        err = stderr.read().decode("utf-8", errors="replace")
        rc = stdout.channel.recv_exit_status()
        return out, err, rc


if __name__ == "__main__":
    cfg = load_config()
    if cfg.get("sftp", {}).get("password"):
        with SFTPClient() as sftp:
            sftp.ensure_remote_dir()
            print("✅ SFTP ok, remote dir ready:", sftp.remote_dir)
            # 探测 DWS cli
            out, err, rc = sftp.run_command("which dws || echo NOT_FOUND")
            print("dws which:", out.strip(), err.strip(), "rc=", rc)
    else:
        print("SFTP_PASSWORD 未配置，跳过")
