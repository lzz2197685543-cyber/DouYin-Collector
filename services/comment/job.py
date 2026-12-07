"""评论任务：一批作品 ID → 评论表（+ 可选评论人表）。

跟作品抓取一样，CLI 和 GUI 都只调这一层。入口是「作品 ID 列表」而不是链接，
因为上游可能是单条视频、CSV 文件、或者刚抓完的博主全部作品 —— 全都最后归成 ID 列表。
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional

from core.api import ApiError, DouyinApi, RiskControlError, SessionExpiredError
from core.browser import BrowserSession, launch
from core.login import LoginError, snapshot_status
from services.comment.fetcher import CommentFetcher, CommentFetchResult
from services.comment.models import CommentItem, Commenter
from services.comment.table_store import comments_root, export_by_video
from utils.logger import get_logger

log = get_logger("douyin_comment")

OnEvent = Optional[Callable[[str], None]]
OnVideo = Optional[Callable[[int, int, str, int], None]]


@dataclass
class CommentOptions:
    """一次评论抓取的参数。"""

    video_ids: List[str] = field(default_factory=list)
    #: 作品 ID → 标题。只用于日志和导出目录名，可空
    titles: Dict[str, str] = field(default_factory=dict)
    #: 每条视频最多抓多少条评论
    #: 每条视频最多抓多少条评论；**0 = 全部**（翻到 has_more=0，安全阀 2 万条）
    per_video_limit: int = 50
    #: 是否补评论人资料（粉丝数等），会慢很多
    include_commenters: bool = False
    #: 补资料的人数上限
    max_commenters: int = 300
    #: csv / excel / json
    fmt: str = "csv"
    headless: bool = True
    min_interval: float = 1.2
    #: 博主昵称（博主模式下的来源）。只写进每个文件夹的「视频信息.txt」，不影响目录结构
    folder: str = ""
    #: 这批评论是从哪来的：``blogger`` / ``search`` / ``video``（单条或批量文件）。
    #: 结果页用它决定这批评论该显示在哪个视图里 —— 不带上它的话，
    #: 博主任务的评论会跑到搜索结果页上（踩过）。
    origin: str = "video"
    #: 导出根目录。**由调用方按来源决定**：
    #: 博主 → ``data/exports/<博主>/评论``；搜索 → ``data/exports/搜索_<关键词>/评论``；
    #: 单条视频 / 批量文件 → ``data/exports/抖音评论``（默认）。
    #: 这样"评论属于谁"在文件管理器里一眼就看出来，不用回头翻日志。
    export_root: Optional[Path] = None


@dataclass
class CommentOutcome:
    ok: bool = False
    comments: List[CommentItem] = field(default_factory=list)
    commenters: List[Commenter] = field(default_factory=list)
    export_paths: List[Path] = field(default_factory=list)
    #: 导出根目录（data/exports/抖音评论），GUI 的「打开目录」用它
    export_root: Optional[Path] = None
    error: str = ""
    videos_total: int = 0
    videos_done: int = 0
    pages: int = 0
    elapsed_s: float = 0.0
    api_summary: str = ""
    failed: List[tuple] = field(default_factory=list)
    #: 作品 ID → 服务端统计的评论总数（不用抓完就能知道）
    totals: Dict[str, int] = field(default_factory=dict)
    #: 来源（blogger / search / video），结果页按它归位
    origin: str = "video"


class CommentJob:
    def __init__(
        self,
        options: CommentOptions,
        *,
        on_event: OnEvent = None,
        on_video: OnVideo = None,
        should_stop: Optional[Callable[[], bool]] = None,
    ) -> None:
        self.options = options
        self.on_event = on_event
        self.on_video = on_video
        self.should_stop = should_stop
        self._session: Optional[BrowserSession] = None

    def _emit(self, text: str) -> None:
        log.info(text)
        if self.on_event:
            try:
                self.on_event(text)
            except Exception:  # noqa: BLE001
                pass

    def _video_cb(self, index: int, total: int, aweme_id: str, count: int) -> None:
        if self.on_video:
            try:
                self.on_video(index, total, aweme_id, count)
            except Exception:  # noqa: BLE001
                pass

    @staticmethod
    def _page_title(api: DouyinApi) -> str:
        """从当前页面标题里抠出作品标题（形如「标题 - 抖音」）。抠不到就返回空。"""
        try:
            raw = api.page.title() or ""
        except Exception:  # noqa: BLE001
            return ""
        for suffix in (" - 抖音", "-抖音", " - Douyin", "_抖音"):
            if raw.endswith(suffix):
                raw = raw[: -len(suffix)]
                break
        raw = raw.strip()
        # 页面没真正打开时标题只有一个"抖音"，别拿它当作品标题
        if raw in ("", "抖音", "Douyin"):
            return ""
        return raw[:80]

    # ------------------------------------------------------------------ 主流程

    def run(self) -> CommentOutcome:
        started = time.time()
        outcome = CommentOutcome(
            videos_total=len(self.options.video_ids), origin=self.options.origin
        )

        if not self.options.video_ids:
            outcome.error = "没有要抓评论的作品。请先选视频（链接/ID/文件），或先抓一个博主。"
            self._emit(f"⛔ {outcome.error}")
            return outcome

        status = snapshot_status()
        if not status["valid"]:
            outcome.error = status["reason"] + "\n请先在左下角扫码登录。"
            self._emit(f"⛔ {status['reason']}")
            return outcome
        self._emit(status["reason"])

        try:
            self._emit("启动浏览器…")
            self._session = launch(headless=self.options.headless)
            api = DouyinApi(
                self._session, min_interval=self.options.min_interval, on_event=self._emit
            )

            first = self.options.video_ids[0]
            self._emit("打开第一条视频（建立 uifid 上下文并等待签名组件就绪）…")
            api.open_video(first)

            # 单条视频模式下没人告诉我们要抓的作品标题，导出的「视频信息.txt」就只剩一串 ID。
            # 反正这一页已经打开了，顺手把页面标题记下来，零成本。
            titles = dict(self.options.titles)
            if not titles.get(first):
                captured = self._page_title(api)
                if captured:
                    titles[first] = captured

            fetcher = CommentFetcher(
                api,
                per_video_limit=self.options.per_video_limit,
                include_commenters=self.options.include_commenters,
                max_commenters=self.options.max_commenters,
                on_event=self._emit,
                on_video=self._video_cb,
                should_stop=self.should_stop,
            )
            result: CommentFetchResult = fetcher.fetch(
                self.options.video_ids, titles=titles
            )

            outcome.comments = result.comments
            outcome.commenters = result.commenters
            outcome.videos_done = result.videos_done
            outcome.pages = result.pages
            outcome.failed = result.failed
            outcome.totals = result.totals
            outcome.api_summary = api.summary()
            if result.totals:
                self._emit("各视频的服务端评论总数（不用抓完就能看到）：")
                for aweme_id, total in list(result.totals.items())[:10]:
                    label = titles.get(aweme_id) or aweme_id
                    self._emit(f"   {label}：{total:,} 条")
            if result.error:
                outcome.error = result.error

            if not result.comments:
                outcome.error = outcome.error or "没有抓到任何评论（可能视频本身没有评论）"
                self._emit(f"⛔ {outcome.error}")
                return outcome

            # 一条视频一个文件夹，文件夹名就是作品 ID —— 打开目录就知道评论属于哪条视频
            videos_with_comments = {item.aweme_id for item in result.comments}
            self._emit(
                f"导出 {len(result.comments)} 条评论，按作品分 {len(videos_with_comments)} 个文件夹"
                f"（{self.options.fmt.upper()}）…"
            )
            outcome.export_paths = export_by_video(
                result.comments,
                result.commenters,
                fmt=self.options.fmt,
                root_dir=self.options.export_root,
                titles=titles,
                blogger=self.options.folder,
            )
            outcome.export_root = comments_root(self.options.export_root)
            # 文件多的时候别把日志刷爆，只报前几个
            for path in outcome.export_paths[:6]:
                self._emit(f"   {path}")
            rest = len(outcome.export_paths) - 6
            if rest > 0:
                self._emit(f"   …还有 {rest} 个文件")
            self._emit(f"✅ 已导出到：{outcome.export_root}（每个子文件夹 = 一条视频的作品 ID）")
            outcome.ok = True
            return outcome

        except LoginError as exc:
            outcome.error = exc.message
            self._emit(f"⛔ {exc.message}")
            return outcome
        except SessionExpiredError as exc:
            outcome.error = f"{exc.message}\n请重新扫码登录。"
            self._emit(f"⛔ {exc.message}")
            return outcome
        except RiskControlError as exc:
            outcome.error = (
                f"被风控拦下：{exc.message}\n"
                "建议：把设置里的「请求间隔」调大，或稍后再试。"
            )
            self._emit(f"⛔ {outcome.error}")
            return outcome
        except ApiError as exc:
            outcome.error = exc.message
            self._emit(f"⛔ {exc.message}")
            return outcome
        except Exception as exc:  # noqa: BLE001
            outcome.error = f"{type(exc).__name__}: {exc}"
            self._emit(f"⛔ 未预期错误：{outcome.error}")
            log.exception("评论任务异常")
            return outcome
        finally:
            if self._session is not None:
                self._session.close()
                self._session = None
            outcome.elapsed_s = round(time.time() - started, 1)
            self._emit(f"评论任务结束，用时 {outcome.elapsed_s} 秒")
