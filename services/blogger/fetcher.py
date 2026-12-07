"""抓一个博主的全部作品。

翻页规则（依据真实响应样本）：

* 第一页 ``max_cursor=0``；
* 之后把上一页返回的 ``max_cursor`` 原样传回去；
* ``has_more == 0`` 时结束；
* ``max_cursor`` 没变说明服务端在应付我们（常见于触到风控），必须主动停，否则死循环。

另外两个坑：

1. **置顶作品会重复出现**。第一页的 ``is_top=1`` 那几条，在后续页里还会再回来一次，
   所以必须按 ``aweme_id`` 去重，否则导出表里会有重复行；
2. **博主作品数不一定准**。``aweme_count`` 是主页缓存值，跟实际能翻到的不一致
   （隐藏、删除、仅自己可见都会差）。所以进度以"已抓到多少条"为准，不拿它算百分比。
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

from services.blogger.models import AuthorProfile, VideoItem
from utils.logger import get_logger

log = get_logger("douyin_fetcher")


@dataclass
class FetchResult:
    """一次抓取的结果。失败时也返回它，只是 ``error`` 非空 —— 这样 GUI 能把
    已抓到的部分正常导出，而不是整批丢掉。"""

    profile: Optional[AuthorProfile] = None
    videos: List[VideoItem] = field(default_factory=list)
    pages: int = 0
    elapsed_s: float = 0.0
    error: str = ""
    truncated: bool = False

    @property
    def ok(self) -> bool:
        return not self.error

    @property
    def count(self) -> int:
        return len(self.videos)


class BloggerFetcher:
    """作品抓取器。

    :param api: 已打开的 :class:`core.api.DouyinApi`
    :param page_size: 每页条数。18 是网页默认值，别调大（越大越容易触发风控）
    :param max_pages: 安全上限，防止死循环把博主几千条的老视频全翻一遍
    """

    def __init__(
        self,
        api: Any,
        *,
        page_size: int = 18,
        max_pages: int = 300,
        on_event: Optional[Callable[[str], None]] = None,
        on_page: Optional[Callable[[int, int, int, bool], None]] = None,
        should_stop: Optional[Callable[[], bool]] = None,
    ) -> None:
        self.api = api
        self.page_size = page_size
        self.max_pages = max_pages
        self.on_event = on_event
        self.on_page = on_page
        self.should_stop = should_stop

    # ------------------------------------------------------------------ 工具

    def _emit(self, text: str) -> None:
        log.info(text)
        if self.on_event:
            try:
                self.on_event(text)
            except Exception:  # noqa: BLE001
                pass

    def _page_cb(self, page_no: int, total: int, page_new: int, has_more: bool) -> None:
        if self.on_page:
            try:
                self.on_page(page_no, total, page_new, has_more)
            except Exception:  # noqa: BLE001
                pass

    def _stopping(self) -> bool:
        try:
            return bool(self.should_stop and self.should_stop())
        except Exception:  # noqa: BLE001
            return False

    # ------------------------------------------------------------------ 作者

    def fetch_profile(self, sec_uid: str) -> AuthorProfile:
        """抓主页信息。失败不致命 —— 名字取不到就用 sec_uid 当标识。"""
        try:
            data = self.api.profile(sec_uid)
            profile = AuthorProfile.from_response(data, sec_uid)
            if profile.nickname:
                self._emit(f"博主：{profile.nickname}"
                           + (f"（抖音号 {profile.unique_id}）" if profile.unique_id else ""))
            return profile
        except Exception as exc:  # noqa: BLE001 —— 主页信息只是附属，接口变了下也要能抓
            self._emit(f"⚠️ 取主页信息失败：{exc}")
            return AuthorProfile(sec_uid=sec_uid)

    # ------------------------------------------------------------------ 作品

    def fetch_videos(
        self,
        sec_uid: str,
        *,
        limit: Optional[int] = None,
        profile: Optional[AuthorProfile] = None,
    ) -> FetchResult:
        """抓全部作品。

        :param limit: 只抓前 N 条（试跑用）
        """
        started = time.time()
        result = FetchResult(profile=profile or AuthorProfile(sec_uid=sec_uid))

        cursor = "0"
        seen: set[str] = set()
        page_no = 0
        last_reported = 0

        while True:
            if self._stopping():
                result.error = "用户已停止"
                break
            if page_no >= self.max_pages:
                result.truncated = True
                self._emit(f"⚠️ 已达页数上限 {self.max_pages}，停止翻页")
                break

            try:
                data = self.api.post_list(sec_uid, cursor=cursor, count=self.page_size)
            except Exception as exc:  # noqa: BLE001
                # 保留已抓到的部分，交给上层决定要不要导出
                result.error = str(exc)
                self._emit(f"❌ 第 {page_no + 1} 页失败：{exc}")
                break

            awemes = data.get("aweme_list") or []
            page_no += 1
            new_count = 0
            for aweme in awemes:
                item = VideoItem.from_aweme(aweme)
                if not item.aweme_id or item.aweme_id in seen:
                    continue
                seen.add(item.aweme_id)
                result.videos.append(item)
                new_count += 1

            has_more = bool(data.get("has_more"))
            next_cursor = str(data.get("max_cursor") or "")

            if new_count:
                self._emit(
                    f"第 {page_no} 页：新增 {new_count} 条"
                    + (f"（本页 {len(awemes)} 条含重复）" if new_count < len(awemes) else "")
                    + f"，累计 {len(result.videos)} 条"
                )
            elif awemes:
                self._emit(f"第 {page_no} 页全是重复作品，继续翻下一页")

            result.pages = page_no
            self._page_cb(page_no, len(result.videos), new_count, has_more)

            if limit is not None and len(result.videos) >= limit:
                result.videos = result.videos[:limit]
                result.truncated = True
                self._emit(f"已达到本次上限 {limit} 条，停止")
                break

            if not has_more:
                self._emit("已到最后一页")
                break

            if not next_cursor or next_cursor == cursor:
                # 服务端没给新游标却还说要继续 —— 这是死循环信号，必须自己停
                self._emit(f"⚠️ 游标没有推进（{cursor!r}），停止翻页避免死循环")
                result.truncated = True
                break

            if not awemes:
                self._emit("⚠️ 本页空列表但 has_more=1，停止翻页")
                result.truncated = True
                break

            cursor = next_cursor
            last_reported = len(result.videos)

        result.pages = max(result.pages, page_no)
        result.elapsed_s = round(time.time() - started, 1)
        self._emit(
            f"抓取结束：{result.count} 条 / {result.pages} 页 / {result.elapsed_s} 秒"
            + (f"，中断原因：{result.error}" if result.error else "")
        )
        return result
