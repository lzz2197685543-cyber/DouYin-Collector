"""按昵称 / 抖音号搜博主。

抖音主页链接里只有 ``sec_uid``，而用户手里通常只有**抖音号**（那串字母数字）或者
昵称，所以必须能搜。这里用「综合搜索」接口 ``/aweme/v1/web/general/search/single/``：

* 它的返回是**混合结果**，用户只是其中一块 —— ``data`` 数组里 ``type == 4`` 的块
  才是用户列表，其余是视频/直播/商品。只认 ``user_list`` 会漏。
* 搜索页本身被风控得很死（headless 直接给"验证码中间页"），但**接口本身**在任意
  页面上下文里都能调通，所以这里不打开搜索页，直接走页面内 fetch。

**实测的两种关键词差别很大**（这是这个模块最反直觉的地方）：

* 抖音号 ``365814939`` → 第一页就有用户卡片，直接命中「宁夏博物馆」；
* 中文昵称 ``宁夏博物馆`` → 翻 5 页、甚至把 830KB 的流式首屏全读完，``type == 4``
  的用户卡片**一个都没有**（服务端就是不给你排用户，换成真人浏览器搜也一样）。

所以昵称走**兜底**：从视频结果的 ``author`` 里反查 —— 视频列表里一定有该博主的作品，
作者昵称和关键词精确相等的那个就是它。这条路比"告诉用户搜不到"有用得多。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from config import setting
from utils.ids import pick_unique_id


@dataclass
class UserHit:
    """一条搜索命中。字段名跟抖音响应里的一致，方便对照。"""

    sec_uid: str = ""
    nickname: str = ""
    unique_id: str = ""
    short_id: str = ""
    uid: str = ""
    follower_count: int = 0
    total_favorited: int = 0
    aweme_count: int = 0
    signature: str = ""
    verify: str = ""
    avatar: str = ""
    raw: Dict[str, Any] = field(default_factory=dict, repr=False)

    @classmethod
    def from_user_info(cls, info: Dict[str, Any]) -> "UserHit":
        avatar = ""
        for key in ("avatar_thumb", "avatar_medium", "avatar_larger"):
            urls = ((info.get(key) or {}).get("url_list") or [])
            if urls:
                avatar = urls[0]
                break
        return cls(
            sec_uid=info.get("sec_uid") or "",
            nickname=info.get("nickname") or "",
            unique_id=pick_unique_id(info),
            short_id=str(info.get("short_id") or ""),
            uid=str(info.get("uid") or ""),
            follower_count=int(info.get("follower_count") or 0),
            total_favorited=int(info.get("total_favorited") or 0),
            aweme_count=int(info.get("aweme_count") or 0),
            signature=(info.get("signature") or "").strip(),
            verify=(info.get("custom_verify") or info.get("enterprise_verify_reason") or ""),
            avatar=avatar,
            raw=info,
        )

    @property
    def title(self) -> str:
        """给下拉列表用的一行文字。"""
        bits = [self.nickname or "（无昵称）"]
        if self.unique_id:
            bits.append(f"抖音号 {self.unique_id}")
        if self.follower_count:
            bits.append(f"粉丝 {self.follower_count:,}")
        if self.verify:
            bits.append(self.verify)
        return "  ·  ".join(bits)


class UserSearcher:
    """搜索博主。复用 :class:`core.api.DouyinApi` 的传输层（限速、重试、风控识别）。"""

    def __init__(self, api, count: int = 10) -> None:
        self.api = api
        self.count = max(1, min(20, int(count)))

    def search(self, keyword: str, limit: int = 10, on_event=None) -> List[UserHit]:
        """按关键词搜博主，返回去重后的命中列表（可能为空）。"""
        keyword = (keyword or "").strip()
        if not keyword:
            return []

        hits: List[UserHit] = []
        seen = set()
        offset = 0
        pages = 0
        authors: List[UserHit] = []
        author_seen = set()

        while len(hits) < limit and pages < 5:
            params = dict(setting.SEARCH_PARAMS)
            params.update(
                {
                    "keyword": keyword,
                    "offset": str(offset),
                    "count": str(self.count),
                    # search_id 传空也能通（实测），省得先做一次"预热搜索"
                    "search_id": "",
                    "need_filter_settings": "1" if offset == 0 else "0",
                }
            )
            data = self.api.get_json(setting.SEARCH_API, params)
            pages += 1

            added = 0
            for block in data.get("data") or []:
                if not isinstance(block, dict):
                    continue
                if block.get("type") != setting.SEARCH_USER_BLOCK_TYPE:
                    continue
                for entry in block.get("user_list") or []:
                    info = (entry or {}).get("user_info") or {}
                    hit = UserHit.from_user_info(info)
                    if not hit.sec_uid or hit.sec_uid in seen:
                        continue
                    seen.add(hit.sec_uid)
                    hits.append(hit)
                    added += 1

            # 顺手把视频结果里的作者收起来，用户卡片缺失时兜底
            for author in self._authors(data):
                if author.sec_uid and author.sec_uid not in author_seen:
                    author_seen.add(author.sec_uid)
                    authors.append(author)

            if on_event:
                on_event("search", f"搜索第 {pages} 页：新增 {added} 个博主，累计 {len(hits)} 个")

            # 注意：**不能**因为这一页没用户卡片就停。实测搜「宁夏博物馆」时第一页
            # 全是视频块（type 1），用户卡片在后面几页才出现；而搜「人民日报」第一页就有。
            # 所以只有"没有下一页"才算搜完。
            if not data.get("has_more"):
                break
            offset += self.count

        if not hits:
            hits = self._match_authors(authors, keyword, limit, on_event)

        return hits[:limit]

    # ------------------------------------------------------------------ 兜底

    @staticmethod
    def _authors(data: Dict[str, Any]) -> List[UserHit]:
        """从视频块里扒作者。只在"用户卡片搜不到"时用得上。"""
        found: List[UserHit] = []
        for block in (data or {}).get("data") or []:
            if not isinstance(block, dict):
                continue
            info = (block.get("aweme_info") or {}).get("author")
            if not isinstance(info, dict):
                # 有的块是 aweme_list
                for aweme in block.get("aweme_list") or []:
                    info = (aweme or {}).get("author")
                    if isinstance(info, dict):
                        found.append(UserHit.from_user_info(info))
                continue
            found.append(UserHit.from_user_info(info))
        return found

    def _match_authors(
        self, authors: List[UserHit], keyword: str, limit: int, on_event=None
    ) -> List[UserHit]:
        """昵称精确匹配（同一名字可能有山寨号，取粉丝最多的那个）。

        只认**精确相等**：搜「宁夏博物馆」时视频里会出现一堆"致敬宁夏博物馆"的号，
        包含匹配会把它们也捞进来。名字相同、粉丝最多的那个基本就是本人。
        """
        target = keyword.strip().lower()
        matched = [a for a in authors if (a.nickname or "").strip().lower() == target]
        if not matched:
            # 抖音号形式的兜底：作者对象里的 unique_id / short_id
            matched = [a for a in authors
                       if target in {(a.unique_id or "").lower(), (a.short_id or "").lower()}]
        if not matched:
            if on_event:
                on_event("search", "用户卡片没出现，视频作者里也没匹配到同名博主")
            return []

        matched.sort(key=lambda a: a.follower_count, reverse=True)
        best = matched[0]
        if not best.follower_count:
            # 视频作者对象里没有粉丝数/抖音号，补一次主页接口（就一次，值当）
            try:
                data = self.api.profile(best.sec_uid)
                info = (data or {}).get("user") or {}
                if info:
                    enriched = UserHit.from_user_info(info)
                    if not enriched.sec_uid:
                        enriched.sec_uid = best.sec_uid
                    best = enriched
                    matched[0] = enriched
            except Exception:  # noqa: BLE001
                pass
        if on_event:
            on_event("search", f"用户卡片缺失，从视频作者里反查到「{best.nickname}」")
        return matched[:limit]

    def first(self, keyword: str) -> Optional[UserHit]:
        hits = self.search(keyword, limit=1)
        return hits[0] if hits else None
