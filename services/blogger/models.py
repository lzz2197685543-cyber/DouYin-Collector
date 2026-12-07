"""数据模型：把抖音那坨三百多个字段的 aweme 收敛成我们能用的十几个。

字段口径一律以 ``js_reverse_cache/samples/post_page_1.json``（真实响应样本）为准，
不凭记忆写：

* 时长：``video.duration`` 是毫秒（``aweme.duration`` 同值），对外统一给秒；
* 横竖屏：``video.width/height`` 判断，注意抖音有些作品这两个是 0，此时返回"未知"
  而不是硬猜 —— 老代码就是这里一律按"横屏"输出，污染了整张表；
* 播放量：``statistics.play_count`` 经常是 0（作者没公开），0 就输出空字符串，
  避免被下游当成"真的没人看"。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, Optional

from utils.ids import pick_unique_id

#: 导出表头。位置稳定，下游脚本按列名取值，不要随便调顺序。
EXPORT_HEADERS = [
    "aweme_id",
    "作者",
    "标题",
    "发布时间",
    "时长(秒)",
    "横竖屏",
    "点赞数",
    "评论数",
    "收藏数",
    "转发数",
    "播放数",
    "是否置顶",
    "视频链接",
    "视频直链",
    "封面直链",
    "音频链接",
    "音乐标题",
    "音乐作者",
    "是否原声",
    "抓取时间",
]


def _first_url(url_list: Any) -> str:
    if isinstance(url_list, list) and url_list:
        return str(url_list[0])
    return ""


@dataclass
class VideoItem:
    """一条作品。"""

    aweme_id: str
    desc: str
    create_time: int
    duration_ms: int
    width: int
    height: int
    digg_count: int = 0
    comment_count: int = 0
    collect_count: int = 0
    share_count: int = 0
    play_count: int = 0
    is_top: bool = False
    aweme_type: int = 0
    author_name: str = ""
    share_url: str = ""
    play_url: str = ""
    cover_url: str = ""
    #: 作品挂的音频（`music.play_url`）。`is_original_sound` 为真时它就是视频原声，
    #: 可以直接拿去转写；为假时这是作者配的 BGM，视频里的说话声不在这个文件里
    music_url: str = ""
    music_title: str = ""
    music_author: str = ""
    music_id: str = ""
    music_is_original: bool = False
    #: 备用直链（不同 CDN 节点 / 不同编码），下载失败时轮着试
    play_url_fallbacks: list = field(default_factory=list)
    raw: Dict[str, Any] = field(default_factory=dict, repr=False)

    # ------------------------------------------------------------------ 构造

    @classmethod
    def from_aweme(cls, aweme: Dict[str, Any]) -> "VideoItem":
        video = aweme.get("video") or {}
        stats = aweme.get("statistics") or {}
        author = aweme.get("author") or {}
        music = aweme.get("music") or {}

        # 直链：优先最高码率的 bit_rate，它比 play_addr 默认值更稳（play_addr 偶尔给 240p）
        primary = ""
        fallbacks: list[str] = []
        bit_rates = video.get("bit_rate") or []
        if isinstance(bit_rates, list) and bit_rates:
            first = bit_rates[0].get("play_addr") or {}
            primary = _first_url(first.get("url_list"))
            fallbacks.extend(first.get("url_list") or [])
        if not primary:
            primary = _first_url((video.get("play_addr") or {}).get("url_list"))
            fallbacks.extend((video.get("play_addr") or {}).get("url_list") or [])
        for key in ("play_addr_h264", "play_addr_265"):
            fallbacks.extend((video.get(key) or {}).get("url_list") or [])
        # 去重并保持原顺序，同时把主链排在最前
        seen: set[str] = set()
        ordered: list[str] = []
        for url in [primary] + fallbacks:
            if url and url not in seen:
                seen.add(url)
                ordered.append(url)

        return cls(
            aweme_id=str(aweme.get("aweme_id") or ""),
            desc=str(aweme.get("desc") or ""),
            create_time=int(aweme.get("create_time") or 0),
            duration_ms=int(video.get("duration") or aweme.get("duration") or 0),
            width=int(video.get("width") or 0),
            height=int(video.get("height") or 0),
            digg_count=int(stats.get("digg_count") or 0),
            comment_count=int(stats.get("comment_count") or 0),
            collect_count=int(stats.get("collect_count") or 0),
            share_count=int(stats.get("share_count") or 0),
            play_count=int(stats.get("play_count") or 0),
            is_top=bool(aweme.get("is_top")),
            aweme_type=int(aweme.get("aweme_type") or 0),
            author_name=str(author.get("nickname") or ""),
            share_url=str(aweme.get("share_url") or ""),
            play_url=ordered[0] if ordered else "",
            cover_url=_first_url((video.get("cover") or {}).get("url_list")),
            music_url=_first_url((music.get("play_url") or {}).get("url_list")),
            music_title=str(music.get("title") or ""),
            music_author=str(music.get("author") or ""),
            music_id=str(music.get("id") or ""),
            music_is_original=bool(music.get("is_original_sound")),
            play_url_fallbacks=ordered[1:],
            raw=aweme,
        )

    # ------------------------------------------------------------------ 派生

    @property
    def is_image_post(self) -> bool:
        """图文作品。``aweme_type`` 2/68 是图集，抖音给它们的 ``video.duration`` 是 0，
        老代码直接除以 1000 后显示"0 秒"，看不出是图文还是数据错了。"""
        return self.aweme_type in (2, 68) or not self.play_url

    @property
    def orientation(self) -> str:
        if self.is_image_post:
            return "图文"
        if not self.width or not self.height:
            return "未知"
        if self.width == self.height:
            return "方形"
        return "竖屏" if self.height > self.width else "横屏"

    @property
    def published_ts(self) -> int:
        """发布时间的 Unix 秒。筛选"一天内/一周内"直接拿它算，不用解析字符串。"""
        try:
            return int(self.create_time or 0)
        except (TypeError, ValueError):
            return 0

    @property
    def duration_s(self) -> float:
        return round(self.duration_ms / 1000, 1)

    @property
    def duration_text(self) -> str:
        """给界面看的时长：图文没有时长，显示「-」而不是 0。"""
        if not self.duration_ms or self.is_image_post:
            return "-"
        return f"{self.duration_s:.0f}s"

    @property
    def published_at(self) -> str:
        if not self.create_time:
            return ""
        return datetime.fromtimestamp(self.create_time).strftime("%Y-%m-%d %H:%M:%S")

    @property
    def page_url(self) -> str:
        return f"https://www.douyin.com/video/{self.aweme_id}" if self.aweme_id else ""

    def to_row(self, *, crawled_at: Optional[str] = None) -> Dict[str, Any]:
        """导出用的一行。键和 :data:`EXPORT_HEADERS` 一一对应。"""
        return {
            "aweme_id": self.aweme_id,
            "作者": self.author_name,
            "标题": self.desc,
            "发布时间": self.published_at,
            "时长(秒)": "" if self.is_image_post else self.duration_s,
            "横竖屏": self.orientation,
            "点赞数": self.digg_count,
            "评论数": self.comment_count,
            "收藏数": self.collect_count,
            "转发数": self.share_count,
            # 0 意味着作者没公开，写空更像"没数据"而不是"零播放"
            "播放数": self.play_count or "",
            "是否置顶": "是" if self.is_top else "",
            "视频链接": self.page_url,
            "视频直链": self.play_url,
            "封面直链": self.cover_url,
            "音频链接": self.music_url,
            "音乐标题": self.music_title,
            "音乐作者": self.music_author,
            # 空 = 没音频；"否" = 有音频但不是这条视频的原声（配的 BGM），转写会得到音乐声
            "是否原声": ("是" if self.music_is_original
                        else ("否" if self.music_url else "")),
            "抓取时间": crawled_at or datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }


@dataclass
class AuthorProfile:
    """博主主页信息。"""

    sec_uid: str
    nickname: str = ""
    unique_id: str = ""
    signature: str = ""
    follower_count: int = 0
    following_count: int = 0
    aweme_count: int = 0
    total_favorited: int = 0
    avatar: str = ""
    raw: Dict[str, Any] = field(default_factory=dict, repr=False)

    @classmethod
    def from_response(cls, data: Dict[str, Any], sec_uid: str = "") -> "AuthorProfile":
        user = data.get("user") or data.get("user_info") or {}
        return cls(
            sec_uid=str(user.get("sec_uid") or sec_uid),
            nickname=str(user.get("nickname") or ""),
            unique_id=pick_unique_id(user),
            signature=str(user.get("signature") or ""),
            follower_count=int(user.get("follower_count") or 0),
            following_count=int(user.get("following_count") or 0),
            aweme_count=int(user.get("aweme_count") or 0),
            total_favorited=int(user.get("total_favorited") or 0),
            avatar=_first_url((user.get("avatar_larger") or {}).get("url_list")),
            raw=user,
        )

    def to_row(self) -> Dict[str, Any]:
        return {
            "昵称": self.nickname,
            "抖音号": self.unique_id or "未公开",
            "sec_uid": self.sec_uid,
            "粉丝数": self.follower_count,
            "关注数": self.following_count,
            "作品数": self.aweme_count,
            "获赞总数": self.total_favorited,
            "简介": self.signature,
        }
