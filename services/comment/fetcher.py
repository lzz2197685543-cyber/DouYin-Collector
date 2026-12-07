"""抓评论：按作品 ID 列表翻页抓一级评论，可选再补评论人资料。

三个刻意的设计：

* **按作品 ID 抓，不按博主抓**。这样同一条链路既能服务"单条视频"，也能服务
  "CSV 里的一批作品"，还能服务"刚抓完的博主全部作品"。
* **评论人资料是单独一步**。评论响应里没有粉丝数，要逐个打用户信息接口，
  一人一次请求；一部热门视频可能有几千个评论人，所以做了上限和开关。
* **某条视频失败不影响整体**。抖音对单条视频的评论区偶尔会 403，记下来继续下一条，
  最后在报告里列出失败的作品 —— 比整批重来友好。
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Sequence

from core.api import ApiError, RiskControlError, SessionExpiredError
from services.comment.models import CommentItem, Commenter

#: 单条视频最多翻多少页，防止某个大热门评论无限翻下去
MAX_PAGES_PER_VIDEO = 50

#: 「抓全部评论」时的安全阀：热门视频几十万条评论，翻到天荒地老不现实。
#: 这个上限不是产品限制，是防呆 —— 正常情况下先到 has_more=0。
MAX_COMMENTS_UNLIMITED = 20000
#: 「抓全部评论」时单条视频最多翻多少页（每页 20 条 → 最多 1000 页）
MAX_PAGES_UNLIMITED = 1000


@dataclass
class CommentFetchResult:
    comments: List[CommentItem] = field(default_factory=list)
    commenters: List[Commenter] = field(default_factory=list)
    videos_total: int = 0
    videos_done: int = 0
    pages: int = 0
    elapsed_s: float = 0.0
    #: 抓失败的作品：[(aweme_id, 原因)]
    failed: List[tuple] = field(default_factory=list)
    error: str = ""
    stopped: bool = False
    #: 作品 ID → 服务端统计的**评论总数**。第一页响应里就有 ``total``，
    #: 所以不用抓完就能告诉用户"这条视频一共 N 条评论"，用来判断值不值得全抓。
    totals: Dict[str, int] = field(default_factory=dict)


class CommentFetcher:
    def __init__(
        self,
        api,
        *,
        per_video_limit: int = 50,
        page_size: int = 20,
        include_commenters: bool = False,
        max_commenters: int = 300,
        on_event: Optional[Callable[[str], None]] = None,
        on_video: Optional[Callable[[int, int, str, int], None]] = None,
        should_stop: Optional[Callable[[], bool]] = None,
    ) -> None:
        self.api = api
        #: ``<= 0`` 表示"这条件视频的评论全都要"（一直翻到 has_more=0，仍受安全阀约束）
        self.per_video_limit = int(per_video_limit)
        self.unlimited = self.per_video_limit <= 0
        self.page_size = max(1, min(50, int(page_size)))
        self.include_commenters = include_commenters
        self.max_commenters = max(1, int(max_commenters))
        self.on_event = on_event
        self.on_video = on_video
        self.should_stop = should_stop
        self._commenters: Dict[str, Commenter] = {}

    # ------------------------------------------------------------------ 工具

    def _emit(self, text: str) -> None:
        if self.on_event:
            try:
                self.on_event(text)
            except Exception:  # noqa: BLE001
                pass

    def _stopped(self) -> bool:
        return bool(self.should_stop and self.should_stop())

    def _remember_commenter(self, item: CommentItem) -> None:
        """按 sec_uid 聚合评论人。同一个人在一批视频里评论多次只出现一行。"""
        if not item.user_sec_uid:
            return
        entry = self._commenters.get(item.user_sec_uid)
        if entry is None:
            entry = Commenter(
                sec_uid=item.user_sec_uid,
                nickname=item.user_nickname,
                unique_id=item.user_unique_id,
                uid=item.user_uid,
                ip_label=item.ip_label,
            )
            self._commenters[item.user_sec_uid] = entry
        entry.comment_count += 1
        entry.digg_total += item.digg_count

    # ------------------------------------------------------------------ 主流程

    def fetch(self, video_ids: Sequence[str], titles: Optional[Dict[str, str]] = None) -> CommentFetchResult:
        titles = titles or {}
        result = CommentFetchResult(videos_total=len(video_ids))
        started = time.time()
        consecutive_risk = 0

        for index, aweme_id in enumerate(video_ids, start=1):
            if self._stopped():
                result.stopped = True
                break

            label = titles.get(aweme_id) or aweme_id
            self._emit(f"（{index}/{result.videos_total}）抓评论：{label}")
            got = 0
            try:
                got = self._fetch_one(aweme_id, result)
                consecutive_risk = 0
            except SessionExpiredError as exc:
                result.error = f"登录态失效，已停止：{exc}"
                self._emit(f"⛔ {result.error}")
                break
            except RiskControlError as exc:
                consecutive_risk += 1
                result.failed.append((aweme_id, f"风控：{exc}"))
                self._emit(f"⚠️ 被风控，跳过这条：{exc}")
                if consecutive_risk >= 2:
                    result.error = "连续两条被风控，先停一下（去设置里把请求间隔调大）"
                    self._emit(f"⛔ {result.error}")
                    break
            except ApiError as exc:
                result.failed.append((aweme_id, str(exc)))
                self._emit(f"⚠️ 这条失败，跳过：{exc}")

            result.videos_done += 1
            if self.on_video:
                try:
                    self.on_video(index, result.videos_total, aweme_id, got)
                except Exception:  # noqa: BLE001
                    pass

        # 补评论人资料（可选、慢）
        if self.include_commenters and self._commenters and not result.error:
            self._enrich_commenters(result)

        result.commenters = sorted(
            self._commenters.values(), key=lambda c: (-c.comment_count, -c.digg_total)
        )
        result.elapsed_s = round(time.time() - started, 1)
        return result

    def _fetch_one(self, aweme_id: str, result: CommentFetchResult) -> int:
        """抓一条视频的评论，返回条数。异常向上抛给 fetch 统一处理。"""
        cursor = "0"
        got = 0
        pages = 0
        limit = MAX_COMMENTS_UNLIMITED if self.unlimited else self.per_video_limit
        page_cap = MAX_PAGES_UNLIMITED if self.unlimited else MAX_PAGES_PER_VIDEO

        while got < limit and pages < page_cap:
            if self._stopped():
                result.stopped = True
                break

            data = self.api.comments(aweme_id, cursor=cursor, count=self.page_size)
            items = data.get("comments") or []
            pages += 1
            result.pages += 1

            # 第一页就有 total（服务端统计的评论总数），先记下来：用户看日志就知道
            # 这条视频到底有多少评论，再决定是抓 50 条还是「全部」。
            if aweme_id not in result.totals:
                try:
                    total = int(data.get("total") or 0)
                except (TypeError, ValueError):
                    total = 0
                if total:
                    result.totals[aweme_id] = total
                    self._emit(f"    服务端统计：这条视频共 {total:,} 条评论")

            if not items:
                break

            for raw in items:
                item = CommentItem.from_comment(raw, aweme_id)
                if not item.cid:
                    continue
                result.comments.append(item)
                self._remember_commenter(item)
                got += 1
                if got >= limit:
                    break

            has_more = data.get("has_more")
            next_cursor = str(data.get("cursor") or "")
            if not has_more or not next_cursor or next_cursor == cursor:
                break
            cursor = next_cursor

        # 只有"撞到我们自己的上限"才提示；翻到服务端 has_more=0 就别说上限
        total = result.totals.get(aweme_id)
        suffix = f"（服务端共 {total:,} 条）" if total else ""
        self._emit(f"    这条拿到 {got} 条评论" + ("（已达上限）" if got >= limit else "") + suffix)
        return got

    def _enrich_commenters(self, result: CommentFetchResult) -> None:
        """补粉丝数等资料。逐个请求，失败就跳过 —— 这些字段是"加分项"，不能拖垮主流程。"""
        targets = result.commenters or sorted(
            self._commenters.values(), key=lambda c: -c.comment_count
        )
        limit = min(len(targets), self.max_commenters)
        self._emit(f"补评论人资料：{limit} 个（每人一次请求，会比较慢）")

        for index, person in enumerate(targets[:limit], start=1):
            if self._stopped():
                result.stopped = True
                return
            try:
                data = self.api.profile(person.sec_uid)
                user = data.get("user") or {}
                if user:
                    person.merge_profile(user)
            except (ApiError, SessionExpiredError) as exc:
                self._emit(f"    第 {index} 个补资料失败（跳过）：{exc}")

            if index % 10 == 0 or index == limit:
                self._emit(f"    已完成 {index}/{limit}")
