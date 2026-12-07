"""单条视频下载（见 :mod:`services.download.service` 顶部说明）。"""

from services.download.service import (
    DOWNLOAD_DIR_NAME,
    DownloadOptions,
    DownloadOutcome,
    VideoDownloadJob,
)

__all__ = [
    "DOWNLOAD_DIR_NAME",
    "DownloadOptions",
    "DownloadOutcome",
    "VideoDownloadJob",
]
