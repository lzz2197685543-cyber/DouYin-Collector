"""单条视频下载。

和 :mod:`services.blogger.downloader` 的区别：那边是"博主几百条作品批量下"，
这边是"用户粘一条链接，就要这一个 mp4"。所以：

* 只打一次详情接口（``/aweme/v1/web/aweme/detail/``）拿直链 —— 列表里的直链带时效
  签名，隔天就 403，现取最稳；
* 文件名不用 ``001_`` 序号（只有一条，加了反而挡着标题）；
* 顺手把这条视频的评论总数、点赞数报给用户 —— 同一份详情响应里就有，零成本。
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from core.api import ApiError, DouyinApi, RiskControlError, SessionExpiredError
from core.browser import BrowserSession, launch
from core.login import LoginError, snapshot_status
from services.blogger.models import VideoItem
from utils.logger import get_logger
from utils.paths import EXPORT_DIR, ensure_dir

log = get_logger("douyin_download")

OnEvent = Optional[Callable[[str], None]]

#: 单视频默认落到这里。和博主批量下载的 ``<博主>/视频/`` 分开，
#: 免得用户分不清"这条是我单独下的还是博主那一批里的"。
DOWNLOAD_DIR_NAME = "视频下载"


@dataclass
class DownloadOptions:
    aweme_id: str = ""
    #: 用户直接给的 mp4 直链。给了它就不打详情接口、不开浏览器
    url: str = ""
    #: 直链模式下的文件名标题（为空就用 aweme_id / 时间戳）
    title: str = ""
    #: 落盘目录，默认 ``data/exports/视频下载``
    out_dir: Optional[Path] = None
    headless: bool = True
    min_interval: float = 1.2


@dataclass
class DownloadOutcome:
    ok: bool = False
    aweme_id: str = ""
    title: str = ""
    author: str = ""
    path: Optional[Path] = None
    size: int = 0
    duration_s: float = 0.0
    #: 服务端统计的评论总数（详情接口里带的，不用抓评论就知道）
    comment_count: int = 0
    digg_count: int = 0
    is_image_post: bool = False
    error: str = ""
    elapsed_s: float = 0.0
    api_summary: str = ""
    #: 实际用的直链（直链模式原样回填，方便界面展示/复制）
    play_url: str = ""


class VideoDownloadJob:
    def __init__(self, options: DownloadOptions, *, on_event: OnEvent = None) -> None:
        self.options = options
        self.on_event = on_event
        self._session: Optional[BrowserSession] = None

    def _emit(self, text: str) -> None:
        log.info(text)
        if self.on_event:
            try:
                self.on_event(text)
            except Exception:  # noqa: BLE001
                pass

    def _run_direct(self, started: float, outcome: DownloadOutcome) -> DownloadOutcome:
        """直链模式：不查详情、不开浏览器，带 Referer 直接取流。

        直链是**签名 + 防盗链**的：浏览器直接打开会 403（没有 Referer），
        所以这里固定带 ``Referer: https://www.douyin.com/``，和批量下载器一致。
        """
        url = (self.options.url or "").strip()
        if not re.match(r"^https?://", url, re.I):
            outcome.error = "这不是一条 http(s) 链接。"
            self._emit(f"⛔ {outcome.error}")
            return outcome

        outcome.play_url = url
        aweme_id = self.options.aweme_id or f"direct_{int(time.time())}"
        item = VideoItem(
            aweme_id=aweme_id,
            desc=self.options.title or "",
            create_time=0, duration_ms=0, width=0, height=0,
            play_url=url,
            share_url=f"https://www.douyin.com/video/{aweme_id}"
            if aweme_id.isdigit() else "https://www.douyin.com/",
        )
        out_dir = ensure_dir(self.options.out_dir or (EXPORT_DIR / DOWNLOAD_DIR_NAME))
        self._emit("直链模式：不启动浏览器，带 Referer 直接下载…")
        self._emit(f"开始下载 → {out_dir}")

        from services.blogger.downloader import VideoDownloader

        downloader = VideoDownloader(
            out_dir, cookies={}, concurrency=1, on_event=self._emit, numbered=False,
        )
        report = downloader.download([item])
        if not report.ok and not report.skipped:
            failed_ids = "、".join(report.failed) if report.failed else "这条链接"
            outcome.error = (
                f"下载失败（{failed_ids}）：直链可能已过期（签名通常几小时）"
                "或不是视频流；换「单条链接」模式让它现取现下"
            )
            self._emit(f"⛔ {outcome.error}")
            return outcome
        if report.skipped:
            self._emit("这个链接的文件之前已经下过了，直接复用")

        matches = sorted(out_dir.glob(f"*{aweme_id}*.mp4"), key=lambda p: p.stat().st_mtime)
        if matches:
            outcome.path = matches[-1]
            outcome.size = outcome.path.stat().st_size
        outcome.ok = True
        if outcome.path is not None:
            self._emit(f"✅ 已保存：{outcome.path}（{outcome.size / 1024 / 1024:.1f} MB）")
        return outcome

    def run(self) -> DownloadOutcome:
        started = time.time()
        outcome = DownloadOutcome(aweme_id=self.options.aweme_id)

        if self.options.url:
            return self._run_direct(started, outcome)

        if not self.options.aweme_id:
            outcome.error = "没有作品 ID。先粘贴视频链接或作品 ID。"
            self._emit(f"⛔ {outcome.error}")
            return outcome

        status = snapshot_status()
        if not status["valid"]:
            outcome.error = status["reason"] + "\n请先在左下角扫码登录。"
            self._emit(f"⛔ {status['reason']}")
            return outcome

        try:
            self._emit("启动浏览器…")
            self._session = launch(headless=self.options.headless)
            api = DouyinApi(
                self._session, min_interval=self.options.min_interval, on_event=self._emit
            )
            # 详情接口要 uifid 上下文，先把这个视频页打开（顺便等签名组件就绪）
            self._emit("打开视频页（建立 uifid 上下文）…")
            api.open_video(self.options.aweme_id)

            self._emit("请求详情（播放直链 / 评论总数）…")
            detail = api.detail(self.options.aweme_id)
            aweme = detail.get("aweme_detail") or {}
            if not aweme:
                outcome.error = "详情接口没返回作品（可能已删除 / 私密 / 需要登录）"
                self._emit(f"⛔ {outcome.error}")
                return outcome

            item = VideoItem.from_aweme(aweme)
            outcome.title = item.desc or ""
            outcome.author = item.author_name
            outcome.duration_s = item.duration_s
            outcome.comment_count = int(item.comment_count or 0)
            outcome.digg_count = int(item.digg_count or 0)
            outcome.is_image_post = item.is_image_post
            outcome.api_summary = api.summary()

            self._emit(
                f"📄 {outcome.title[:40] or '（无标题）'}"
                f" · 作者 {outcome.author or '—'} · {outcome.duration_s:.0f} 秒"
            )
            # 用户最关心的一个数：这条视频到底有多少评论（详情里直接给，不用抓）
            self._emit(f"💬 该视频评论总数：{outcome.comment_count:,} 条")

            if item.is_image_post:
                outcome.error = "这条是图文作品，没有视频文件可下载。"
                self._emit(f"⛔ {outcome.error}")
                return outcome

            from services.blogger.downloader import VideoDownloader

            out_dir = ensure_dir(self.options.out_dir or (EXPORT_DIR / DOWNLOAD_DIR_NAME))
            try:
                from core.login import cookie_dict

                cookies = cookie_dict()
            except Exception:  # noqa: BLE001
                cookies = {}

            self._emit(f"开始下载 → {out_dir}")
            downloader = VideoDownloader(
                out_dir, cookies=cookies, concurrency=1,
                on_event=self._emit, numbered=False,
            )
            report = downloader.download([item])
            # "已经下过了"也是成功：下载器会跳过已存在的同名文件，这时 report.ok=0，
            # 但文件就躺在那儿（第一版把这种情况报成"直链已过期"，用户一脸问号）。
            if not report.ok and not report.skipped:
                outcome.error = "；".join(report.failed) or "下载失败（直链可能已过期）"
                self._emit(f"⛔ {outcome.error}")
                return outcome
            if report.skipped:
                self._emit("这个视频之前已经下过了，直接复用磁盘上的文件")

            # 下载器返回的是汇总，具体文件名得自己找回来
            matches = sorted(out_dir.glob(f"*{item.aweme_id}*.mp4"))
            if matches:
                outcome.path = matches[0]
                outcome.size = matches[0].stat().st_size
            outcome.ok = True
            if outcome.path is not None:
                self._emit(f"✅ 已保存：{outcome.path}（{outcome.size / 1024 / 1024:.1f} MB）")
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
            outcome.error = f"被风控拦下：{exc.message}\n建议稍后再试，或把请求间隔调大。"
            self._emit(f"⛔ {outcome.error}")
            return outcome
        except ApiError as exc:
            outcome.error = exc.message
            self._emit(f"⛔ {exc.message}")
            return outcome
        except Exception as exc:  # noqa: BLE001
            outcome.error = f"{type(exc).__name__}: {exc}"
            self._emit(f"⛔ 未预期错误：{outcome.error}")
            log.exception("单视频下载异常")
            return outcome
        finally:
            if self._session is not None:
                self._session.close()
                self._session = None
            outcome.elapsed_s = round(time.time() - started, 1)
            self._emit(f"下载任务结束，用时 {outcome.elapsed_s} 秒")
