"""评论与评论人两张表的数据结构。

字段**全部照真实响应抄**（样本：``js_reverse_cache/samples/comment_page_1.json``），
有两个容易想当然的地方：

1. 评论里的 ``user`` 对象**没有** ``follower_count`` / ``aweme_count`` —— 抖音只给昵称、
   抖音号、签名这类"展示用"字段。想要粉丝数必须再打一次用户信息接口，
   所以"评论人信息"是一个独立模块（可选，慢一些）。
2. 评论时间是**秒级**时间戳（``create_time``），而作品时间也是秒级，
   别顺手当成毫秒除以 1000。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List

from utils.ids import pick_unique_id

#: 评论表列顺序（CSV/Excel 共用）
COMMENT_HEADERS: List[str] = [
    "作品ID",
    "评论ID",
    "评论内容",
    "点赞数",
    "回复数",
    "IP属地",
    "发布时间",
    "是否置顶",
    "评论人昵称",
    "评论人抖音号",
    "评论人sec_uid",
    "评论人uid",
]

#: 评论人表列顺序
COMMENTER_HEADERS: List[str] = [
    "评论人昵称",
    "抖音号",
    "sec_uid",
    "uid",
    "IP属地",
    "评论条数",
    "这些评论获赞",
    "粉丝数",
    "作品数",
    "总获赞",
    "认证",
    "个人简介",
    "主页链接",
]


def _to_int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


@dataclass
class CommentItem:
    aweme_id: str
    cid: str
    text: str
    create_time: int
    digg_count: int = 0
    reply_total: int = 0
    ip_label: str = ""
    is_top: bool = False
    user_nickname: str = ""
    user_unique_id: str = ""
    user_sec_uid: str = ""
    user_uid: str = ""
    raw: Dict[str, Any] = field(default_factory=dict, repr=False)

    @classmethod
    def from_comment(cls, item: Dict[str, Any], aweme_id: str = "") -> "CommentItem":
        user = item.get("user") or {}
        return cls(
            aweme_id=str(item.get("aweme_id") or aweme_id),
            cid=str(item.get("cid") or ""),
            text=(item.get("text") or "").strip(),
            create_time=_to_int(item.get("create_time")),
            digg_count=_to_int(item.get("digg_count")),
            reply_total=_to_int(item.get("reply_comment_total")),
            ip_label=item.get("ip_label") or "",
            is_top=bool(item.get("stick_position")),
            user_nickname=user.get("nickname") or "",
            user_unique_id=pick_unique_id(user),
            user_sec_uid=user.get("sec_uid") or "",
            user_uid=str(user.get("uid") or ""),
            raw=item,
        )

    @property
    def published_at(self) -> str:
        if not self.create_time:
            return ""
        try:
            return datetime.fromtimestamp(self.create_time).strftime("%Y-%m-%d %H:%M:%S")
        except (OverflowError, OSError, ValueError):
            return ""

    def to_row(self) -> Dict[str, Any]:
        return {
            "作品ID": self.aweme_id,
            "评论ID": self.cid,
            "评论内容": self.text,
            "点赞数": self.digg_count,
            "回复数": self.reply_total,
            "IP属地": self.ip_label,
            "发布时间": self.published_at,
            "是否置顶": "是" if self.is_top else "",
            "评论人昵称": self.user_nickname,
            "评论人抖音号": self.user_unique_id,
            "评论人sec_uid": self.user_sec_uid,
            "评论人uid": self.user_uid,
        }


@dataclass
class Commenter:
    """一个评论人。按 ``sec_uid`` 去重聚合出来的。"""

    sec_uid: str
    nickname: str = ""
    unique_id: str = ""
    uid: str = ""
    signature: str = ""
    ip_label: str = ""
    region: str = ""
    verify: str = ""
    comment_count: int = 0
    digg_total: int = 0
    follower_count: int = 0
    aweme_count: int = 0
    total_favorited: int = 0
    #: 是否已经补过详细资料（粉丝数那几项）
    enriched: bool = False

    @classmethod
    def from_user(cls, user: Dict[str, Any]) -> "Commenter":
        return cls(
            sec_uid=user.get("sec_uid") or "",
            nickname=user.get("nickname") or "",
            unique_id=pick_unique_id(user),
            uid=str(user.get("uid") or ""),
            signature=(user.get("signature") or "").strip(),
            region=user.get("region") or "",
            verify=(user.get("custom_verify") or user.get("enterprise_verify_reason") or ""),
        )

    def merge_profile(self, user: Dict[str, Any]) -> None:
        """把用户信息接口返回的字段补进来（评论响应里没有的那些）。"""
        self.follower_count = _to_int(user.get("follower_count")) or self.follower_count
        self.aweme_count = _to_int(user.get("aweme_count")) or self.aweme_count
        self.total_favorited = _to_int(user.get("total_favorited")) or self.total_favorited
        self.signature = (user.get("signature") or "").strip() or self.signature
        self.region = user.get("region") or self.region
        self.verify = (user.get("custom_verify")
                       or user.get("enterprise_verify_reason") or self.verify)
        self.nickname = user.get("nickname") or self.nickname
        self.unique_id = pick_unique_id(user) or self.unique_id
        self.enriched = True

    @property
    def home_url(self) -> str:
        return f"https://www.douyin.com/user/{self.sec_uid}" if self.sec_uid else ""

    def to_row(self) -> Dict[str, Any]:
        return {
            "评论人昵称": self.nickname,
            "抖音号": self.unique_id,
            "sec_uid": self.sec_uid,
            "uid": self.uid,
            "IP属地": self.ip_label,
            "评论条数": self.comment_count,
            "这些评论获赞": self.digg_total,
            "粉丝数": self.follower_count if self.enriched else "",
            "作品数": self.aweme_count if self.enriched else "",
            "总获赞": self.total_favorited if self.enriched else "",
            "认证": self.verify,
            "个人简介": self.signature,
            "主页链接": self.home_url,
        }
