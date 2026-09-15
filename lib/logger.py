"""日志配置：loguru 双写（控制台 + 文件）"""
import sys
from pathlib import Path

from loguru import logger as _logger

LOG_FORMAT = "<green>{time:YYYY-MM-DD HH:mm:ss}</green> | <level>{level: <8}</level> | <cyan>{name}</cyan>:<cyan>{function}</cyan>:<cyan>{line}</cyan> - <level>{message}</level>"


def setup_logger(log_file: str | Path | None = None) -> "_logger.__class__":
    """配置 logger；返回 logger 实例"""
    _logger.remove()
    sink = sys.stderr or sys.__stdout__
    if sink is not None:
        _logger.add(sink, format=LOG_FORMAT, level="INFO", colorize=False)
    elif log_file:
        _logger.add(str(log_file), format=LOG_FORMAT, level="DEBUG", encoding="utf-8")
    if log_file:
        log_path = Path(log_file)
        log_path.parent.mkdir(parents=True, exist_ok=True)
        _logger.add(
            str(log_path),
            format=LOG_FORMAT,
            level="DEBUG",
            rotation="10 MB",
            retention="7 days",
            encoding="utf-8",
        )
    return _logger


log = _logger


if __name__ == "__main__":
    log = setup_logger()
    log.info("logger ok")
