"""搜索结果的数据结构：视频 / 用户 / 直播间。

**一个必须先说清的事实**：抖音 Web 搜索页的四个页签，后端并没有四个不同接口。

实测（``recon/p3/probe_search_types.py`` + ``probe_search_tabs.py``）：

* `search_channel` / `search_source` / `type` 这几个"看起来像页签开关"的参数，
  ``/aweme/v1/web/general/search/single/`` **全都忽略** —— 传 ``aweme_user_web``
  和传 ``aweme_general`` 返回的是一模一样的视频列表；
* ``/aweme/v1/web/search/item/``、``/aweme/v1/web/discover/search/`` 这两个
  "视频/用户搜索"专用路径，我们这边发过去是 200 + **零字节**（服务端静默丢弃）；
* ``/aweme/v1/web/live/search/`` 是**真的能用**，返回 ``data[].lives``。

所以四个页签在本项目里的实现是：

===========  ============================================================
页签          实现方式
===========  ============================================================
综合          general search 原样，视频 + 偶尔出现的用户卡片一起收
视频          same，只保留视频块
用户          用户卡片（``type == 4``）；没有时退化成"从视频作者里找同名"
直播          ``/aweme/v1/web/live/search/``
===========  ============================================================

用户卡片这条链路本来就不稳定（搜昵称时服务端一个都不给），所以"用户"页签
实际复用的是**博主搜索**那套逻辑（``UserSearcher``），不是另写一份。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from services.blogger.models import VideoItem

#: 直播间表头
LIVE_HEADERS: List[str] = [
    "直播间ID",
    "标题",
    "主播",
    "抖音号",
    "在线人数",
    "累计观看",
    "开播时间",
    "直播间链接",
    "封面",
]


def _first_url(value: Any) -> str:
    if isinstance(value, dict):
        urls = value.get("url_list") or []
        return str(urls[0]) if urls else ""
    if isinstance(value, list) and value:
        return str(value[0])
    return ""


@dataclass
class LiveHit:
    """一个直播间（搜索结果里的 ``lives`` 块）。"""

    room_id: str = ""
    title: str = ""
    nickname: str = ""
    unique_id: str = ""
    sec_uid: str = ""
    uid: str = ""
    user_count: int = 0
    total_user: int = 0
    create_time: int = 0
    cover: str = ""
    raw: Dict[str, Any] = field(default_factory=dict, repr=False)

    @classmethod
    def from_block(cls, block: Dict[str, Any]) -> "LiveHit":
        """``lives`` 块里真正有用的信息塞在一根 JSON 字符串 ``rawdata`` 里。

        标题、在线人数、累计观看都只在这里；``author`` 只给昵称和 room_id。
        """
        author = block.get("author") or {}
        room: Dict[str, Any] = {}
        raw = block.get("rawdata")
        if isinstance(raw, str) and raw:
            try:
                room = json.loads(raw)
            except (json.JSONDecodeError, TypeError):
                room = {}
        stats = room.get("stats") or {}
        owner = room.get("owner") or author
        return cls(
            room_id=str(room.get("id_str") or room.get("id")
                        or author.get("room_id_str") or author.get("room_id") or ""),
            title=str(room.get("title") or ""),
            nickname=str(author.get("nickname") or owner.get("nickname") or ""),
            unique_id=str(author.get("short_id") or author.get("unique_id")
                          or owner.get("short_id") or ""),
            sec_uid=str(author.get("sec_uid") or ""),
            uid=str(author.get("uid") or owner.get("id") or ""),
            user_count=int(room.get("user_count") or stats.get("user_count") or 0),
            total_user=int(stats.get("total_user") or 0),
            create_time=int(room.get("create_time") or 0),
            cover=_first_url(room.get("cover")) or _first_url(author.get("avatar_thumb")),
            raw=block,
        )

    @property
    def url(self) -> str:
        return f"https://live.douyin.com/{self.room_id}" if self.room_id else ""

    @property
    def started_at(self) -> str:
        if not self.create_time:
            return ""
        from datetime import datetime

        try:
            return datetime.fromtimestamp(self.create_time).strftime("%Y-%m-%d %H:%M")
        except (OverflowError, OSError, ValueError):
            return ""

    def to_row(self) -> Dict[str, Any]:
        return {
            "直播间ID": self.room_id,
            "标题": self.title,
            "主播": self.nickname,
            "抖音号": self.unique_id,
            "在线人数": self.user_count,
            "累计观看": self.total_user,
            "开播时间": self.started_at,
            "直播间链接": self.url,
            "封面": self.cover,
        }


#: 筛选界面的分组定义：键 → (标题, [(取值, 文案), ...])，第一项就是"不限"。
#: 放在 models 里是为了让 GUI 弹窗和 :meth:`SearchFilters.api_params` 共用一份取值表，
#: 加个选项不会一边有、一边忘了。
FILTER_CHOICES: List[tuple] = [
    ("sort", "排序", [("general", "综合"), ("latest", "最新"), ("likes", "最多点赞")]),
    ("publish", "时间", [("all", "不限"), ("day", "一天内"), ("week", "一周内"),
                         ("half_year", "半年内")]),
    ("duration", "时长", [("all", "不限"), ("short", "1 分钟内"), ("mid", "1-5 分钟"),
                          ("long", "5 分钟以上")]),
    ("content", "内容", [("all", "不限"), ("video", "视频"), ("image", "图文")]),
]


@dataclass
class SearchFilters:
    """搜索筛选条件（排序 / 发布时间 / 时长 / 内容形式）。

    **这是服务端筛选**，不是本地筛。踩过一个大坑，记在这里：

    一开始我用页面内 fetch 直接打 `general/search/single`，把 `sort_type` /
    `publish_time` / `filter_duration` / `content_type` 当普通参数平铺传，
    甚至把后三个塞进 `filter_selected` 的 JSON 里试过 —— 服务端全部照旧返回
    同一批结果，于是我以为接口不认筛选，只能本地筛，还把这句话写进了文档。

    后来**真的打开抖音点了一遍筛选按钮**（`recon/p3/probe_filter_click.py` →
    `probe_filter_matrix_click.py`），抓下页面自己的请求才看明白：差的不是参数名，
    而是三件事：

    1. 筛选值统一装在 **URL 编码的 JSON 字符串** `filter_selected` 里
       （`{"sort_type":"1","publish_time":"180"}`）；
    2. 必须同时带 **`is_filter_search=1`**，否则服务端把 `filter_selected` 当空气；
       （页面还带 `search_channel=aweme_general` / `search_source=tab_search` /
       `list_type=single` / `query_correct_type=1`，一并照抄）
    3. 取值不是 0/1/2/3 档位：`filter_duration` 是**区间字符串**
       （`0-1` / `1-5` / `5-10000`），`sort_type` 里 `1` 是最多点赞、
       `2` 是最新（我原来猜反了）。

    实测（`recon/p3/probe_filter_params.py`，关键词 宁夏博物馆）：

    =================== ===========================================
    参数                 返回
    =================== ===========================================
    `publish_time=1`  2 条，0.76~1.0 天（真的只剩一天内）
    `publish_time=7`  9 条，0.85~5.9 天
    `publish_time=180`9 条，5.9~155 天
    `filter_duration=0-1` 9 条，19.6~59.9 秒
    `filter_duration=5-10000` 8 条，302~854 秒
    `content_type=2`  9 条，全是图文（时长 0）
    `sort_type=1`     点赞降序（81.7 万 → 7 千）
    `sort_type=2`     发布两天内的最新视频
    =================== ===========================================

    所以这里只负责把界面上的选项翻译成正确参数；:meth:match 保留下来做
    **事后复核**（服务端偶尔按边界差几秒/几小时，不能用它去删结果，只能提示）。
    """

    #: general 综合 / latest 最新 / likes 最多点赞
    sort: str = "general"
    #: all 不限 / day 一天内 / week 一周内 / half_year 半年内
    publish: str = "all"
    #: all 不限 / short 1分钟内 / mid 1-5分钟 / long 5分钟以上
    duration: str = "all"
    #: all 不限 / video 视频 / image 图文
    content: str = "all"

    #: 服务端取值。sort_type: 1=最多点赞、2=最新（实测，别按直觉写）
    _SORT_API = {"general": "0", "latest": "2", "likes": "1"}
    _PUBLISH_API = {"all": "0", "day": "1", "week": "7", "half_year": "180"}
    #: 时长是**区间字符串**，不是档位数字
    _DURATION_API = {"short": "0-1", "mid": "1-5", "long": "5-10000"}
    _CONTENT_API = {"video": "1", "image": "2"}

    def active(self) -> bool:
        return (self.sort != "general" or self.publish != "all"
                or self.duration != "all" or self.content != "all")

    def selected(self) -> Dict[str, str]:
        """`filter_selected` 里要装的东西（这就是页面请求里的 JSON）。"""
        selected = {
            "sort_type": self._SORT_API.get(self.sort, "0"),
            "publish_time": self._PUBLISH_API.get(self.publish, "0"),
        }
        if self.duration != "all":
            selected["filter_duration"] = self._DURATION_API[self.duration]
        if self.content != "all":
            selected["content_type"] = self._CONTENT_API[self.content]
        return selected

    def api_params(self) -> Dict[str, str]:
        """拼进搜索请求的参数。

        `filter_selected` 必须是**字符串**（requests 会再 URL 编码一次），
        而且必须配 `is_filter_search=1` —— 少了这个开关，服务端直接无视筛选。
        """
        import json

        params = {
            "filter_selected": json.dumps(self.selected(), separators=(",", ":")),
            "is_filter_search": "1",
            # 页面在筛选请求里就是这四个值，照抄最稳
            "search_channel": "aweme_general",
            "search_source": "tab_search",
            "list_type": "single",
            "query_correct_type": "1",
        }
        return params

    def describe(self) -> str:
        bits = []
        if self.sort != "general":
            bits.append({"latest": "最新发布", "likes": "最多点赞"}.get(self.sort, ""))
        if self.publish != "all":
            bits.append({"day": "一天内", "week": "一周内", "half_year": "半年内"}.get(self.publish, ""))
        if self.duration != "all":
            bits.append({"short": "1 分钟内", "mid": "1-5 分钟", "long": "5 分钟以上"}.get(self.duration, ""))
        if self.content != "all":
            bits.append({"video": "只要视频", "image": "只要图文"}.get(self.content, ""))
        return " · ".join(b for b in bits if b) or "不筛选"

    def match(self, item: VideoItem) -> bool:
        """复核一条作品是否符合条件。

        **只用来提示，不用来删结果**：筛选已经由服务端做了，但边界上（比如"一天内"
        返回了 1.02 天前的）会差一点点。发现不一致时日志里提一句，结果照旧保留 ——
        服务端的判断比我们本地算的更权威（它知道作品的真实发布时间的秒级精度）。
        """
        if self.content == "video" and item.is_image_post:
            return False
        if self.content == "image" and not item.is_image_post:
            return False

        if self.duration != "all":
            seconds = item.duration_s
            if self.duration == "short" and not (seconds and seconds < 60):
                return False
            if self.duration == "mid" and not (seconds and 60 <= seconds <= 300):
                return False
            if self.duration == "long" and not (seconds and seconds > 300):
                return False

        if self.publish != "all":
            published = item.published_ts
            if not published:
                return False
            import time as _time

            age_days = (_time.time() - published) / 86400
            cap = {"day": 1, "week": 7, "half_year": 180}.get(self.publish, 0)
            if cap and age_days > cap:
                return False
        return True

    def sort_items(self, items: List[VideoItem]) -> List[VideoItem]:
        """兜底排序（服务端已经排过；只有在它没生效时才看得出差别）。"""
        if self.sort == "likes":
            return sorted(items, key=lambda v: v.digg_count, reverse=True)
        if self.sort == "latest":
            return sorted(items, key=lambda v: v.published_ts or 0, reverse=True)
        return items


@dataclass
class SearchBundle:
    """一次搜索的结果。三个列表至少有一个非空，除非真的没搜到。"""

    keyword: str = ""
    mode: str = "general"
    videos: List[VideoItem] = field(default_factory=list)
    users: List[Any] = field(default_factory=list)   #: List[UserHit]
    lives: List[LiveHit] = field(default_factory=list)
    pages: int = 0
    error: str = ""
    #: 本次用的筛选条件（没筛选时是默认值）
    filters: SearchFilters = field(default_factory=SearchFilters)
    #: 服务端返回的条数（复核时用来对照，正常应等于 len(videos)）
    candidates: int = 0
    #: 筛选后一条不剩（此时 ``videos`` 退回未筛选结果，只在摘要里提示）
    filter_empty: bool = False

    @property
    def total(self) -> int:
        return len(self.videos) + len(self.users) + len(self.lives)

    def summary(self) -> str:
        bits = []
        if self.videos:
            bits.append(f"视频 {len(self.videos)} 条")
        if self.users:
            bits.append(f"用户 {len(self.users)} 个")
        if self.lives:
            bits.append(f"直播间 {len(self.lives)} 个")
        text = "  ·  ".join(bits) or "没有结果"
        if self.filters.active():
            if self.filter_empty:
                text += f"（筛选「{self.filters.describe()}」：一条都没有）"
            else:
                text += f"（筛选：{self.filters.describe()}，服务端筛出 {len(self.videos)} 条）"
        return text
