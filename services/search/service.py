"""搜索：综合 / 视频 / 用户 / 直播。

四个页签为什么这么实现，见 :mod:`services.search.models` 顶部的说明 ——
一句话：后端没给四个接口，只有 `general search` 和 `live/search` 两个能稳定调通。

调用方（GUI / CLI）只关心 ``search(keyword, mode)`` 拿回一个 :class:`SearchBundle`。
"""

from __future__ import annotations

import json
import time

from typing import Any, Callable, Dict, List, Optional

from config import setting
from services.blogger.models import VideoItem
from services.blogger.search import UserHit, UserSearcher
from services.search.models import LiveHit, SearchBundle, SearchFilters

MODES = ("general", "video", "user", "live")

#: 页签的中文名，GUI 直接用
MODE_LABELS = {
    "general": "综合",
    "video": "视频",
    "user": "用户",
    "live": "直播",
}

#: 一次搜索最多翻多少页（每页 count 条）。搜索接口翻页很便宜，但没必要贪。
#: 实际页数按 limit 算（见 _search_videos），这里只是硬上限。
MAX_PAGES = 60


class SearchService:
    def __init__(self, api, count: int = 10) -> None:
        self.api = api
        self.count = max(1, min(20, int(count)))

    # ------------------------------------------------------------------ 入口

    def search(
        self,
        keyword: str,
        mode: str = "general",
        *,
        limit: int = 30,
        filters: Optional[SearchFilters] = None,
        on_event: Optional[Callable[[str], None]] = None,
    ) -> SearchBundle:
        keyword = (keyword or "").strip()
        filters = filters or SearchFilters()
        bundle = SearchBundle(keyword=keyword, mode=mode, filters=filters)
        if not keyword:
            bundle.error = "请输入搜索关键词"
            return bundle
        if mode not in MODES:
            mode = "general"
            bundle.mode = mode

        def emit(text: str) -> None:
            if on_event:
                on_event(text)

        started = time.perf_counter()
        emit(f"开始搜索：关键词「{keyword}」 模式={mode} 上限={limit} 条"
             + (f" 筛选={filters.describe()}" if filters and filters.active() else ""))
        try:
            if mode == "live":
                self._search_live(bundle, limit, emit)
            elif mode == "user":
                self._search_users(bundle, limit, emit)
            else:
                # 筛选由服务端做（filter_selected + is_filter_search=1，见 SearchFilters），
                # 所以这里要多少拿多少，不用再多翻几页凑候选。
                self._search_videos(
                    bundle, limit, only_videos=(mode == "video"),
                    filters=filters, emit=emit,
                )
                self._apply_filters(bundle, limit, emit)
        except Exception as exc:  # noqa: BLE001 —— 搜索失败不该炸掉整个界面
            bundle.error = f"{type(exc).__name__}: {exc}"
        emit(f"搜索结束：视频 {len(bundle.videos)} 条，翻了 {bundle.pages} 页，"
             f"用时 {time.perf_counter() - started:.1f} 秒")
        return bundle

    # ------------------------------------------------------------------ 筛选

    @staticmethod
    def _apply_filters(bundle: SearchBundle, limit: int,
                       emit: Callable[[str], None]) -> None:
        """截断 + **事后复核**。筛选本身是服务端做的，这里只负责说清楚结果。"""
        filters = bundle.filters
        bundle.candidates = len(bundle.videos)
        if not filters.active():
            bundle.videos = bundle.videos[:limit]
            return

        kept = bundle.videos[:limit]
        emit(f"筛选「{filters.describe()}」：服务端返回 {len(kept)} 条")

        # 服务端已经筛过，理论上不该有不符合的；有的话通常是时间边界（差几个小时），
        # 用日志提示就够了，不能拿本地的粗算去删服务端给的结果。
        mismatched = [item for item in kept if not filters.match(item)]
        if mismatched:
            # 别再说成"边界误差"：筛选态走 single 之后还能漏进来的，
            # 基本都是服务端塞的置顶/推荐位，差的是几天而不是几小时。
            emit(f"   ⚠️ 其中 {len(mismatched)} 条按本地口径不符合当前条件"
                 f"（多半是服务端置顶/推荐位），已保留，但你可以不看它")

        if not kept:
            bundle.filter_empty = True
            emit("⚠️ 这个筛选条件一条都没有。放宽时间/时长，或换个关键词试试。")
            return
        bundle.videos = kept

    # ------------------------------------------------------------------ 视频

    def _search_videos(
        self,
        bundle: SearchBundle,
        limit: int,
        *,
        only_videos: bool,
        filters: Optional[SearchFilters] = None,
        emit: Callable[[str], None],
    ) -> None:
        """综合 / 视频页签。综合会顺手把用户卡片也收进来。"""
        filters = filters or SearchFilters()
        seen_videos: set[str] = set()
        seen_users: set[str] = set()
        offset = 0

        # 一次搜索用同一个 search_id（页面的做法），缺了它偶尔会被风控判成异常
        search_id = (self.api.new_search_id()
                     if hasattr(self.api, "new_search_id") else "")
        context = (self.api.web_context_params()
                   if hasattr(self.api, "web_context_params") else {})

        # 要多少条就翻多少页：limit 条 / 每页 count 条，再留一页余量
        page_cap = min(MAX_PAGES, max(1, -(-limit // max(1, self.count)) + 1))
        for page_no in range(1, page_cap + 1):
            page_start = time.perf_counter()
            before = len(bundle.videos)
            params = dict(setting.SEARCH_PARAMS)
            params.update({
                "keyword": bundle.keyword,
                "offset": str(offset),
                "count": str(self.count),
                "search_id": search_id,
                "need_filter_settings": "1" if offset == 0 else "0",
            })
            # 筛选走服务端：filter_selected(JSON) + is_filter_search=1（见 SearchFilters）
            params.update(filters.api_params())
            params.update({k: v for k, v in context.items() if v})
            # 第一页的来源分两种情况：
            # * 不筛选 → 走首屏流式接口（页面第一屏就是它渲染的，条条对得上）；
            # * 有筛选 → **必须走 single**：实测 stream 首屏会夹带一条与筛选无关的
            #   置顶/热门（43 天前的老视频混进"一天内"），single 才干净。
            if offset == 0 and not filters.active():
                blocks, has_more, source = self._first_page(params, emit)
            else:
                data = self._fetch_page(params, emit)
                blocks, has_more, source = data.get("data") or [], data.get("has_more"), "single"
            bundle.pages = page_no

            raw = 0
            for block in blocks:
                if not isinstance(block, dict):
                    continue
                kind = block.get("type")
                if kind == 4 and not only_videos:
                    for entry in block.get("user_list") or []:
                        info = (entry or {}).get("user_info") or {}
                        hit = UserHit.from_user_info(info)
                        if hit.sec_uid and hit.sec_uid not in seen_users:
                            seen_users.add(hit.sec_uid)
                            bundle.users.append(hit)
                for aweme in self._awemes(block):
                    raw += 1
                    item = VideoItem.from_aweme(aweme)
                    if not item.aweme_id or item.aweme_id in seen_videos:
                        continue
                    seen_videos.add(item.aweme_id)
                    bundle.videos.append(item)

            cost = time.perf_counter() - page_start
            emit(f"搜索第 {page_no} 页（{source}）：新增 {len(bundle.videos) - before} 条，"
                 f"累计 {len(bundle.videos)} 条"
                 + (f"，用户 {len(bundle.users)} 个" if bundle.users else "")
                 + f"（{cost:.1f} 秒）")
            if len(bundle.videos) >= limit or not has_more:
                break
            # 关键：按"这一页实际给了几条"前进，不是按 count。
            # 每页经常只给 8~9 条，按 count 推进会凭空跳过几条（实测漏过）。
            offset += raw or self.count

    def _fetch_page(self, params: Dict[str, Any],
                    emit: Callable[[str], None], *, retries: int = 2) -> Dict[str, Any]:
        """取一页搜索结果，顺手处理风控。

        `search_nil_info.search_nil_type == "verify_check"` 表示**被要求验证**，
        不是确实没有结果。这种情况等几秒重试；重试还不行就抛出明确错误，
        免得界面上显示成这个关键词一条都没有。
        """
        import time as _time

        for attempt in range(retries + 1):
            data = self.api.get_json(setting.SEARCH_API, params)
            nil = (data.get("search_nil_info") or {}) if isinstance(data, dict) else {}
            if nil.get("search_nil_type") != "verify_check":
                return data
            if attempt < retries:
                emit(f"⚠️ 搜索被风控拦了一下（verify_check），{3} 秒后重试 {attempt + 1}/{retries}…")
                _time.sleep(3)
        raise RuntimeError(
            "搜索连续被风控拦下（verify_check）。等几十秒再试，或换个关键词/先在界面里手动搜一次。"
        )

    def _first_page(self, params: Dict[str, Any],
                    emit: Callable[[str], None]):
        """第一页：走首屏流式接口 `general/search/stream/`。

        页面打开搜索结果时，第一屏就是这条接口渲染的（它是个 **chunked JSON 流**，
        不是标准 SSE：块之间夹着十六进制长度前缀）。`single?offset=0` 有时排出来的
        东西和它不一致，用户就会觉得"我导出的第一条不是网页上那条"。

        返回 `(blocks, has_more, source)`；stream 解析不了就退回 single，
        不让一个接口的怪脾气把整个搜索搞挂。
        """
        stream_params = dict(params)
        stream_params["list_type"] = "single"
        try:
            text = self.api.get_text(setting.SEARCH_STREAM_API, stream_params)
            blocks, has_more = self._parse_stream(text)
            if blocks:
                return blocks, has_more, "首屏 stream"
            emit("⚠️ 首屏流式接口没解析出作品，退回普通接口拿第一页")
        except Exception as exc:  # noqa: BLE001 —— 退回 single，不中断搜索
            emit(f"⚠️ 首屏流式接口失败（{type(exc).__name__}），退回普通接口：{exc}")
        data = self._fetch_page(params, emit)
        return data.get("data") or [], data.get("has_more"), "single"

    @staticmethod
    def _parse_stream(text: str):
        """解析 chunked JSON 流：一段一段 `raw_decode`，收集 `data` 数组。"""
        decoder = json.JSONDecoder()
        blocks: List[Dict[str, Any]] = []
        seen: set = set()
        has_more = None
        index, size = 0, len(text)
        while index < size:
            if text[index] != "{":
                index += 1
                continue
            try:
                payload, end_index = decoder.raw_decode(text, index)
            except json.JSONDecodeError:
                index += 1
                continue
            if isinstance(payload, dict):
                if "has_more" in payload:
                    has_more = payload.get("has_more")
                for block in payload.get("data") or []:
                    if not isinstance(block, dict):
                        continue
                    key = None
                    info = block.get("aweme_info")
                    if isinstance(info, dict):
                        key = info.get("aweme_id")
                    if key and key in seen:
                        continue
                    if key:
                        seen.add(key)
                    blocks.append(block)
            index = max(end_index, index + 1)
        return blocks, (True if has_more is None else has_more)

    @staticmethod
    def _awemes(block: Dict[str, Any]) -> List[Dict[str, Any]]:
        """一个块里的作品。可能是一个 ``aweme_info``，也可能是一串 ``aweme_list``。"""
        found: List[Dict[str, Any]] = []
        single = block.get("aweme_info")
        if isinstance(single, dict) and single.get("aweme_id"):
            found.append(single)
        for aweme in block.get("aweme_list") or []:
            if isinstance(aweme, dict) and aweme.get("aweme_id"):
                found.append(aweme)
        return found

    # ------------------------------------------------------------------ 用户

    def _search_users(self, bundle: SearchBundle, limit: int,
                      emit: Callable[[str], None]) -> None:
        """用户页签：复用博主搜索（含"从视频作者里反查"的兜底）。"""
        bundle.users = UserSearcher(self.api, count=self.count).search(
            bundle.keyword, limit=limit,
            on_event=lambda _kind, text: emit(text),
        )
        bundle.pages = 1

    # ------------------------------------------------------------------ 直播

    def _search_live(self, bundle: SearchBundle, limit: int,
                     emit: Callable[[str], None]) -> None:
        seen: set[str] = set()
        offset = 0

        for page_no in range(1, MAX_PAGES + 1):
            params = dict(setting.SEARCH_PARAMS)
            params.update({
                "keyword": bundle.keyword,
                "offset": str(offset),
                "count": str(self.count),
            })
            data = self.api.get_json(setting.LIVE_SEARCH_API, params)
            bundle.pages = page_no

            for block in data.get("data") or []:
                lives = (block or {}).get("lives")
                if not isinstance(lives, dict):
                    continue
                hit = LiveHit.from_block(lives)
                if not hit.room_id or hit.room_id in seen:
                    continue
                seen.add(hit.room_id)
                bundle.lives.append(hit)

            emit(f"直播第 {page_no} 页：直播间 {len(bundle.lives)} 个")
            if len(bundle.lives) >= limit or not data.get("has_more"):
                break
            offset = int(data.get("cursor") or (offset + self.count))
