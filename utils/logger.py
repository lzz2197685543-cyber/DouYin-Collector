"""日志：按天切分，保留 30 天，格式和 sd14 其他项目一致。

用法::

    from utils.logger import get_logger
    log = get_logger("douyin_login")
    log.info("...")

同一个名字重复调用返回同一个 logger（logging 模块自己就按名字缓存），
所以不用担心撞 handler 导致一行日志打两遍 —— 下面仍然加了一道 ``logger.handlers``
判断，是因为**模块被 reload 过**的情况下 handler 会被重新挂一次。
"""

from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta
from logging.handlers import TimedRotatingFileHandler
from pathlib import Path

from utils.paths import LOG_DIR, ensure_dir

_FORMAT = "%(asctime)s | %(levelname)-7s | %(name)s | %(message)s"


def _cleanup_old_logs(log_dir: Path, name: str, keep_days: int) -> None:
    """删掉超过保留期的日志文件。

    按文件名里的日期判断而不是 mtime：日志被复制/同步过之后 mtime 会变，
    但文件名里的日期是写死的，更可信。
    """
    cutoff = datetime.now() - timedelta(days=keep_days)
    pattern = re.compile(rf"{re.escape(name)}-(\d{{4}}-\d{{2}}-\d{{2}})\.log")
    for path in log_dir.glob(f"{name}-*.log"):
        match = pattern.match(path.name)
        if not match:
            continue
        try:
            day = datetime.strptime(match.group(1), "%Y-%m-%d")
        except ValueError:
            continue
        if day < cutoff:
            try:
                path.unlink()
            except OSError:
                # 日志被别的进程占着就下轮再删，不能因为清理失败拖垮业务
                pass


def get_logger(name: str, keep_days: int = 30) -> logging.Logger:
    logger = logging.getLogger(name)
    if logger.handlers:
        return logger

    logger.setLevel(logging.INFO)
    logger.propagate = False

    formatter = logging.Formatter(_FORMAT)

    ensure_dir(LOG_DIR)
    today = datetime.now().strftime("%Y-%m-%d")
    file_handler = TimedRotatingFileHandler(
        filename=str(LOG_DIR / f"{name}-{today}.log"),
        when="midnight",
        interval=1,
        backupCount=keep_days,
        encoding="utf-8",
        utc=False,
    )
    file_handler.setFormatter(formatter)

    console = logging.StreamHandler()
    console.setFormatter(formatter)

    logger.addHandler(file_handler)
    logger.addHandler(console)

    _cleanup_old_logs(LOG_DIR, name, keep_days)
    return logger
