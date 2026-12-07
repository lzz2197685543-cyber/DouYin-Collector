"""把"登录态 → 浏览器 → 接口 → 抓取 → 导出"串成一次任务。

CLI 和 GUI 都只调这一层，不各自拼流程。这样以后加"下载视频""抓评论"，
两边自动都有，不会出现"命令行能用、界面里不行"的分叉。

浏览器生命周期由这里管：**一次任务只开一次浏览器**，任务结束就关。
中途任何一步抛异常，``finally`` 也会把它关掉 —— 否则 Chrome 会一直占着 Profile，
下一次任务直接启动失败（sd14 其他项目里踩过太多次）。
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, List, Optional

from core import urls
from core.api import ApiError, DouyinApi, RiskControlError, SessionExpiredError
from core.browser import BrowserSession, launch
from core.login import LoginError, snapshot_status
from services.blogger.fetcher import BloggerFetcher, FetchResult
from services.blogger.models import AuthorProfile, VideoItem
from services.blogger.table_store import export as export_table
from utils.logger import get_logger

log = get_logger("douyin_job")

OnEvent = Optional[Callable[[str], None]]
OnPage = Optional[Callable[[int, int], None]]


@dataclass
class CrawlOptions:
    """一次抓取的参数。GUI 上的每个开关都对应这里的一个字段。"""

    link: str
    #: 只抓前 N 条；None = 全部
    limit: Optional[int] = None
    #: csv / excel / json
    fmt: str = "csv"
    #: 无头运行。GUI 里默认 True，排障时可以关掉看页面
    headless: bool = True
    #: 每页条数
    page_size: int = 18
    #: 页数上限（安全阀）
    max_pages: int = 300
    #: 请求间隔下限（秒），越大越不容易被风控
    min_interval: float = 1.2
    #: 是否把视频文件也下下来
    download_videos: bool = False


@dataclass
class CrawlOutcome:
    ok: bool = False
    sec_uid: str = ""
    profile: Optional[AuthorProfile] = None
    videos: List[VideoItem] = field(default_factory=list)
    export_path: Optional[Path] = None
    error: str = ""
    pages: int = 0
    elapsed_s: float = 0.0
    api_summary: str = ""
    #: 搜索来的结果才有：搜索关键词。用来给导出目录起名、在结果页顶上显示
    keyword: str = ""
    #: 视频下载结果（只有在勾选了下载时才有内容）
    downloaded: int = 0
    download_failed: int = 0
    download_dir: Optional[Path] = None
    #: 一句补充说明（搜索结果里放筛选情况：命中几条 / 候选几条）
    note: str = ""


class CrawlJob:
    def __init__(
        self,
        options: CrawlOptions,
        *,
        on_event: OnEvent = None,
        on_page: OnPage = None,
        should_stop: Optional[Callable[[], bool]] = None,
    ) -> None:
        self.options = options
        self.on_event = on_event
        self.on_page = on_page
        self.should_stop = should_stop
        self._session: Optional[BrowserSession] = None

    # ------------------------------------------------------------------ 事件

    def _emit(self, text: str) -> None:
        log.info(text)
        if self.on_event:
            try:
                self.on_event(text)
            except Exception:  # noqa: BLE001
                pass

    def _page_cb(self, page_no: int, total: int) -> None:
        if self.on_page:
            try:
                self.on_page(page_no, total)
            except Exception:  # noqa: BLE001
                pass

    # ------------------------------------------------------------------ 下载

    def _download_videos(self, outcome: CrawlOutcome, videos: List[VideoItem]) -> None:
        """可选步骤：把作品对应的 mp4 下到导出目录旁边的「视频」子目录。

        为什么不放到导出目录里：几百个 mp4 会把表格文件埋掉，找起来烦。
        """
        from core.login import cookie_dict
        from services.blogger.downloader import VideoDownloader
        from services.blogger.table_store import safe_name
        from utils.paths import EXPORT_DIR

        nickname = safe_name((outcome.profile.nickname if outcome.profile else "") or "抖音博主")
        out_dir = EXPORT_DIR / nickname / "视频"
        try:
            cookies = cookie_dict()
        except Exception:  # noqa: BLE001
            cookies = {}

        downloader = VideoDownloader(
            out_dir,
            cookies=cookies,
            concurrency=2,
            on_event=self._emit,
            on_progress=lambda done, total: self._emit(f"下载进度：{done}/{total}"),
            should_stop=self.should_stop,
        )
        report = downloader.download(videos)
        outcome.downloaded = report.ok
        outcome.download_failed = len(report.failed)
        outcome.download_dir = out_dir
        self._emit(
            f"🎬 视频下载完成：成功 {report.ok} 个，失败 {len(report.failed)} 个"
        )

    # ------------------------------------------------------------------ 主流程

    def run(self) -> CrawlOutcome:
        started = time.time()
        outcome = CrawlOutcome()

        # 1) 登录态：只查快照，不再弹浏览器。没登录就直说，交给 GUI 引导去登录页。
        status = snapshot_status()
        if not status["valid"]:
            outcome.error = status["reason"] + "\n请先在「登录」页扫码登录。"
            self._emit(f"⛔ {status['reason']}")
            return outcome
        self._emit(status["reason"])

        # 2) 解析链接
        try:
            sec_uid = urls.parse(self.options.link)
        except urls.BadLinkError as exc:
            outcome.error = str(exc)
            self._emit(f"⛔ {exc}")
            return outcome
        outcome.sec_uid = sec_uid
        self._emit(f"sec_uid：{sec_uid}")

        # 3) 开浏览器 + 抓
        try:
            self._emit("启动浏览器…")
            self._session = launch(headless=self.options.headless)
            api = DouyinApi(
                self._session, min_interval=self.options.min_interval, on_event=self._emit
            )

            self._emit("打开博主主页（等待签名组件就绪）…")
            api.open(sec_uid)

            fetcher = BloggerFetcher(
                api,
                page_size=self.options.page_size,
                max_pages=self.options.max_pages,
                on_event=self._emit,
                on_page=lambda p, t, n, h: self._page_cb(p, t),
                should_stop=self.should_stop,
            )

            profile = fetcher.fetch_profile(sec_uid)
            outcome.profile = profile

            result: FetchResult = fetcher.fetch_videos(
                sec_uid, limit=self.options.limit, profile=profile
            )
            outcome.videos = result.videos
            outcome.pages = result.pages
            outcome.api_summary = api.summary()

            if result.error and not result.videos:
                outcome.error = result.error
                return outcome
            if result.error:
                # 抓到一半失败：仍然导出，同时把原因带回去
                outcome.error = f"抓取中断，已保存 {result.count} 条。原因：{result.error}"

            # 4) 导出
            if result.videos:
                self._emit(f"导出 {result.count} 条到 {self.options.fmt.upper()}…")
                outcome.export_path = export_table(
                    result.videos, profile, fmt=self.options.fmt
                )
                self._emit(f"✅ 已导出：{outcome.export_path}")
                outcome.ok = True

                # 5) 可选：下载视频文件
                if self.options.download_videos:
                    self._download_videos(outcome, result.videos)
            else:
                outcome.error = outcome.error or "没有抓到任何作品"
                self._emit(f"⛔ {outcome.error}")

            return outcome

        except LoginError as exc:
            outcome.error = exc.message
            self._emit(f"⛔ {exc.message}")
            return outcome
        except SessionExpiredError as exc:
            outcome.error = f"{exc.message}\n请到「登录」页重新扫码。"
            self._emit(f"⛔ {exc.message}")
            return outcome
        except RiskControlError as exc:
            outcome.error = (
                f"被风控拦下：{exc.message}\n"
                "建议：把设置里的「请求间隔」调大，或换个时间再抓。"
            )
            self._emit(f"⛔ {outcome.error}")
            return outcome
        except ApiError as exc:
            outcome.error = exc.message
            self._emit(f"⛔ {exc.message}")
            return outcome
        except Exception as exc:  # noqa: BLE001 —— 兜住所有意外，GUI 不能崩
            outcome.error = f"{type(exc).__name__}: {exc}"
            self._emit(f"⛔ 未预期错误：{outcome.error}")
            log.exception("抓取任务异常")
            return outcome
        finally:
            if self._session is not None:
                self._session.close()
                self._session = None
            outcome.elapsed_s = round(time.time() - started, 1)
            self._emit(f"任务结束，用时 {outcome.elapsed_s} 秒")
