"""批量下载：一个文件里几十上百条视频，一条一条下到本地。

和「单条下载」的区别只有两点，但都重要：

* **只开一次浏览器**。单条下载每条都要 ``launch()``（5~8 秒），100 条就是十几分钟
  纯启动开销；这里复用同一个会话和一个下载器。
* **失败不中断**。第 7 条被风控、第 9 条是图文，后面照下，最后统一报账
  （成功的 / 跳过的 / 失败的），不因为一条坏视频把剩下 90 条丢掉。

``uifid`` 上下文只要建一次：先打开第一条的视频页，后面的详情接口直接用。
真遇到 403 或空数据，再单独打开那一条的视频页重试一次 —— 比每条约 2 秒的
页面加载便宜得多。
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, List, Optional

from core.api import ApiError, DouyinApi, RiskControlError, SessionExpiredError
from core.browser import BrowserSession, launch
from core.login import LoginError, cookie_dict, snapshot_status
from services.blogger.downloader import VideoDownloader
from services.blogger.models import VideoItem
from services.download.service import DOWNLOAD_DIR_NAME
from utils.logger import get_logger
from utils.paths import EXPORT_DIR, ensure_dir

log = get_logger("douyin_download")

OnEvent = Optional[Callable[[str], None]]
OnItem = Optional[Callable[[int, int, str], None]]


@dataclass
class BatchItem:
    """一条视频的下载结果。"""

    aweme_id: str = ""
    ok: bool = False
    skipped: bool = False
    title: str = ""
    author: str = ""
    path: Optional[Path] = None
    size: int = 0
    error: str = ""


@dataclass
class BatchDownloadReport:
    total: int = 0
    items: List[BatchItem] = field(default_factory=list)
    out_dir: Optional[Path] = None
    elapsed_s: float = 0.0
    error: str = ""
    aborted: bool = False

    @property
    def ok(self) -> int:
        return sum(1 for item in self.items if item.ok and not item.skipped)

    @property
    def skipped(self) -> int:
        return sum(1 for item in self.items if item.skipped)

    @property
    def failed(self) -> List[BatchItem]:
        return [item for item in self.items if not item.ok]

    @property
    def total_size(self) -> int:
        return sum(item.size for item in self.items if item.ok)


class BatchDownloadJob:
    def __init__(
        self,
        aweme_ids: List[str],
        *,
        out_dir: Optional[Path] = None,
        headless: bool = True,
        min_interval: float = 1.2,
        on_event: OnEvent = None,
        on_item: OnItem = None,
    ) -> None:
        self.aweme_ids = [str(x).strip() for x in (aweme_ids or []) if str(x).strip()]
        self.options_out_dir = out_dir
        self.headless = headless
        self.min_interval = min_interval
        self.on_event = on_event
        self.on_item = on_item

    def _emit(self, text: str) -> None:
        log.info(text)
        if self.on_event:
            try:
                self.on_event(text)
            except Exception:  # noqa: BLE001
                pass

    def run(self) -> BatchDownloadReport:
        started = time.time()
        report = BatchDownloadReport(total=len(self.aweme_ids))
        report.out_dir = ensure_dir(self.options_out_dir or (EXPORT_DIR / DOWNLOAD_DIR_NAME))

        if not self.aweme_ids:
            report.error = "没有作品 ID"
            self._emit("⛔ 没有要下载的作品 ID")
            return report

        status = snapshot_status()
        if not status["valid"]:
            report.error = status["reason"]
            self._emit(f"⛔ {status['reason']}，请先扫码登录")
            return report

        session: Optional[BrowserSession] = None
        try:
            self._emit(f"批量下载 {len(self.aweme_ids)} 条 → {report.out_dir}")
            session = launch(headless=self.headless)
            api = DouyinApi(session, min_interval=self.min_interval, on_event=self._emit)
            try:
                cookies = cookie_dict()
            except Exception:  # noqa: BLE001
                cookies = {}
            # 逐条调用 download()，序号要接着往下编（否则每条都是 001_）
            downloader = VideoDownloader(
                report.out_dir, cookies=cookies, concurrency=1,
                on_event=self._emit, numbered=True,
            )

            context_ready = False
            for index, aweme_id in enumerate(self.aweme_ids, start=1):
                if self.on_item:
                    try:
                        self.on_item(index, len(self.aweme_ids), aweme_id)
                    except Exception:  # noqa: BLE001
                        pass
                self._emit(f"[{index}/{len(self.aweme_ids)}] {aweme_id}")
                item = BatchItem(aweme_id=aweme_id)
                try:
                    detail = self._detail(api, aweme_id, context_ready)
                    context_ready = True
                    aweme = (detail or {}).get("aweme_detail") or {}
                    if not aweme:
                        raise ApiError("详情接口没返回作品（可能已删除 / 私密）")

                    video = VideoItem.from_aweme(aweme)
                    item.title = video.desc or ""
                    item.author = video.author_name
                    if video.is_image_post:
                        item.error = "图文作品，没有视频文件"
                        self._emit(f"   ⏭ 图文作品，跳过：{item.title[:30]}")
                        report.items.append(item)
                        continue

                    downloader.start_index = index
                    result = downloader.download([video])
                    if not result.ok and not result.skipped:
                        item.error = "；".join(result.failed) or "下载失败（直链可能已过期）"
                    else:
                        item.ok = True
                        item.skipped = bool(result.skipped)
                        matches = sorted(report.out_dir.glob(f"*{aweme_id}*.mp4"))
                        if matches:
                            item.path = matches[0]
                            item.size = matches[0].stat().st_size
                        self._emit(
                            ("   ♻️ 之前下过，复用" if item.skipped else "   ✅ 已保存")
                            + (f"：{item.path.name}（{item.size / 1024 / 1024:.1f} MB）"
                               if item.path else "")
                        )
                except (RiskControlError, SessionExpiredError) as exc:
                    item.error = exc.message
                    self._emit(f"   ⛔ 被风控/登录态打断：{exc.message}")
                    report.items.append(item)
                    report.aborted = True
                    report.error = exc.message
                    break
                except (ApiError, LoginError) as exc:
                    item.error = exc.message
                    self._emit(f"   ⛔ 跳过这条：{exc.message}")
                except Exception as exc:  # noqa: BLE001
                    item.error = f"{type(exc).__name__}: {exc}"
                    self._emit(f"   ⛔ 跳过这条：{item.error}")
                    log.exception("批量下载单条异常：%s", aweme_id)
                report.items.append(item)

            self._emit(
                f"批量下载结束：成功 {report.ok} · 跳过 {report.skipped} · "
                f"失败 {len(report.failed)} · 用时 {time.time() - started:.1f} 秒"
            )
            return report
        except Exception as exc:  # noqa: BLE001
            report.error = f"{type(exc).__name__}: {exc}"
            self._emit(f"⛔ 批量下载中断：{report.error}")
            log.exception("批量下载异常")
            return report
        finally:
            if session is not None:
                session.close()
            report.elapsed_s = round(time.time() - started, 1)

    def _detail(self, api: DouyinApi, aweme_id: str, context_ready: bool) -> dict:
        """请求详情；第一次（或失败时）先打开视频页建立 uifid 上下文再重试一次。"""
        if not context_ready:
            self._emit("   打开视频页（建立 uifid 上下文）…")
            api.open_video(aweme_id)
        try:
            return api.detail(aweme_id)
        except ApiError:
            if context_ready:
                self._emit("   详情失败，重建上下文后重试一次…")
                api.open_video(aweme_id)
                return api.detail(aweme_id)
            raise
