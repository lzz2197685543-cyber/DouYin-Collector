"""下载视频文件（可选模块）。

几个必须处理的现实问题：

* **直链带时效签名**。``v11-weba.douyinvod.com`` 那串 URL 里的 ``/6b0ec9.../`` 是
  签名段，几小时后失效。所以直链不能存下来隔天下载，必须"边抓边下"。
* **要带 Referer**。不带 ``https://www.douyin.com/`` 会被 CDN 直接 403。
* **一条作品有多条直链**。``play_addr`` 和 ``bit_rate[].play_addr`` 指向不同 CDN 节点，
  某条挂了就换下一条，别一失败就放弃。
* **文件名要能看出是哪条视频**。用 ``序号_aweme_id_标题.mp4``，标题清洗掉非法字符并截断。
"""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, List, Optional

from services.blogger.models import VideoItem
from utils.logger import get_logger
from utils.paths import safe_filename

log = get_logger("douyin_download")

_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/157.0.0.0 Safari/537.36"
)
CHUNK = 1024 * 256


@dataclass
class DownloadReport:
    ok: int = 0
    skipped: int = 0
    failed: List[str] = field(default_factory=list)
    bytes: int = 0

    @property
    def total(self) -> int:
        return self.ok + self.skipped + len(self.failed)


class VideoDownloader:
    def __init__(
        self,
        out_dir: Path,
        *,
        cookies: Optional[dict] = None,
        concurrency: int = 2,
        on_event: Optional[Callable[[str], None]] = None,
        on_progress: Optional[Callable[[int, int], None]] = None,
        should_stop: Optional[Callable[[], bool]] = None,
        numbered: bool = True,
        start_index: int = 1,
    ) -> None:
        self.out_dir = Path(out_dir)
        self.cookies = cookies or {}
        self.concurrency = max(1, concurrency)
        self.on_event = on_event
        self.on_progress = on_progress
        self.should_stop = should_stop
        #: 文件名要不要带 ``001_`` 序号。批量下载要（按作品顺序排），
        #: 单条下载不要（序号挡着标题）
        self.numbered = numbered
        self.start_index = max(1, int(start_index))
        self._lock = threading.Lock()
        self._done = 0

    # ------------------------------------------------------------------ 工具

    def _emit(self, text: str) -> None:
        log.info(text)
        if self.on_event:
            try:
                self.on_event(text)
            except Exception:  # noqa: BLE001
                pass

    def _stopping(self) -> bool:
        try:
            return bool(self.should_stop and self.should_stop())
        except Exception:  # noqa: BLE001
            return False

    @staticmethod
    def _filename(index: int, item: VideoItem) -> str:
        title = safe_filename(item.desc or "无标题", fallback="无标题", limit=36)
        return f"{index:03d}_{item.aweme_id}_{title}.mp4"

    def _name_for(self, index: int, item: VideoItem) -> str:
        """单条下载不要序号：``<作品ID>_<标题>.mp4`` 直接看得懂。"""
        if self.numbered:
            return self._filename(index, item)
        title = safe_filename(item.desc or "无标题", fallback="无标题", limit=36)
        return f"{item.aweme_id}_{title}.mp4"

    # ------------------------------------------------------------------ 单条

    def _fetch_one(self, session, url: str, target: Path, referer: str) -> int:
        """下一条直链。返回字节数，失败抛异常。"""
        headers = {
            "user-agent": _UA,
            "referer": referer,
            "accept": "*/*",
            "accept-language": "zh-CN,zh;q=0.9",
            "range": "bytes=0-",
        }
        with session.get(url, headers=headers, stream=True, timeout=(10, 60)) as resp:
            if resp.status_code not in (200, 206):
                raise RuntimeError(f"HTTP {resp.status_code}")
            written = 0
            tmp = target.with_suffix(".mp4.part")
            with open(tmp, "wb") as handle:
                for chunk in resp.iter_content(CHUNK):
                    if self._stopping():
                        raise RuntimeError("用户已停止")
                    if not chunk:
                        continue
                    handle.write(chunk)
                    written += len(chunk)
            if written < 1024:
                tmp.unlink(missing_ok=True)
                raise RuntimeError(f"文件过小（{written} 字节），可能是空响应")
            tmp.replace(target)
            return written

    def _download_one(self, session, index: int, item: VideoItem) -> Optional[int]:
        # 图文作品没有视频直链，直接算"跳过"，不要去请求再报错
        if item.is_image_post or not item.play_url:
            with self._lock:
                self._bump()
            self._emit(f"跳过（图文作品，无视频）：{item.aweme_id}")
            return None

        target = self.out_dir / self._name_for(index, item)
        if target.exists() and target.stat().st_size > 1024:
            with self._lock:
                self._bump()
            self._emit(f"跳过（已存在）：{target.name}")
            return None

        referer = item.page_url or "https://www.douyin.com/"
        urls = [item.play_url] + list(item.play_url_fallbacks)
        urls = [u for u in urls if u]
        last_error = ""
        for url in urls:
            try:
                size = self._fetch_one(session, url, target, referer)
                with self._lock:
                    self._done += 1
                    self._bytes_total += size
                self._emit(f"✅ {target.name}（{size / 1024 / 1024:.1f} MB）")
                self._notify()
                return size
            except Exception as exc:  # noqa: BLE001 —— 换下一条直链
                last_error = str(exc)
                continue

        with self._lock:
            self._done += 1
        self._emit(f"❌ {item.aweme_id} 下载失败：{last_error}")
        self._notify()
        return -1

    def _bump(self) -> None:
        self._done += 1
        self._notify()

    def _notify(self) -> None:
        if self.on_progress:
            try:
                self.on_progress(self._done, self._total)
            except Exception:  # noqa: BLE001
                pass

    # ------------------------------------------------------------------ 批量

    def download(self, items: List[VideoItem]) -> DownloadReport:
        import requests

        self.out_dir.mkdir(parents=True, exist_ok=True)
        report = DownloadReport()
        self._total = len(items)
        self._done = 0
        self._bytes_total = 0

        # 会话复用：一条连接池比每条视频新建连接快得多，也少一次 TLS 握手
        session = requests.Session()
        if self.cookies:
            session.cookies.update(self.cookies)

        self._emit(f"开始下载 {self._total} 个视频 → {self.out_dir}")

        with ThreadPoolExecutor(max_workers=self.concurrency) as pool:
            futures = {
                pool.submit(self._download_one, session, index, item): item
                for index, item in enumerate(items, start=self.start_index)
            }
            for future in as_completed(futures):
                try:
                    result = future.result()
                except Exception as exc:  # noqa: BLE001
                    report.failed.append(f"{futures[future].aweme_id}: {exc}")
                    continue
                if result is None:
                    report.skipped += 1
                elif result < 0:
                    report.failed.append(futures[future].aweme_id)
                else:
                    report.ok += 1
                    report.bytes += result

        session.close()
        self._emit(
            f"下载结束：成功 {report.ok}，跳过 {report.skipped}，失败 {len(report.failed)}，"
            f"共 {report.bytes / 1024 / 1024:.1f} MB"
        )
        return report
