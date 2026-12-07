"""问答库：供应商、模型清单、会话、消息。

为什么用 SQLite 而不是 JSON：会话会一条条长出来，模型清单会整批刷新，
JSON 每次都要全量读写，改一半还可能写坏。``sqlite3`` 是标准库，零依赖。

表结构与 FusionCanvas 保持一致（那边已经踩过：供应商要能禁用、模型要能标记
"这次没拉到"，否则下架的模型会一直挂在列表里）。
"""

from __future__ import annotations

import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from services.chat import secret
from services.chat.models import ChatMessage, Citation, Conversation, ModelInfo, Provider
from utils.logger import get_logger
from utils.paths import DATA_DIR, ensure_dir

log = get_logger("douyin_chat")

DB_PATH = DATA_DIR / "chat.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS providers (
    id                    TEXT PRIMARY KEY,
    name                  TEXT NOT NULL,
    protocol              TEXT NOT NULL DEFAULT 'openai',
    base_url              TEXT NOT NULL,
    auth_type             TEXT NOT NULL DEFAULT 'bearer',
    encrypted_api_key     TEXT NOT NULL DEFAULT '',
    enabled               INTEGER NOT NULL DEFAULT 1,
    status                TEXT NOT NULL DEFAULT 'untested',
    last_error            TEXT NOT NULL DEFAULT '',
    last_tested_at        TEXT NOT NULL DEFAULT '',
    last_synced_at        TEXT NOT NULL DEFAULT '',
    created_at            TEXT NOT NULL,
    updated_at            TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS provider_models (
    id            TEXT PRIMARY KEY,
    provider_id   TEXT NOT NULL,
    model_id      TEXT NOT NULL,
    display_name  TEXT NOT NULL DEFAULT '',
    enabled       INTEGER NOT NULL DEFAULT 1,
    available     INTEGER NOT NULL DEFAULT 1,
    last_seen_at  TEXT NOT NULL DEFAULT '',
    created_at    TEXT NOT NULL,
    UNIQUE (provider_id, model_id)
);

CREATE TABLE IF NOT EXISTS conversations (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    title         TEXT NOT NULL DEFAULT '',
    scope         TEXT NOT NULL DEFAULT 'set',
    context_key   TEXT NOT NULL DEFAULT '',
    provider_id   TEXT NOT NULL DEFAULT '',
    model_id      TEXT NOT NULL DEFAULT '',
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS messages (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id  INTEGER NOT NULL,
    role             TEXT NOT NULL,
    content          TEXT NOT NULL,
    citations        TEXT NOT NULL DEFAULT '[]',
    llm_model        TEXT NOT NULL DEFAULT '',
    elapsed_s        REAL NOT NULL DEFAULT 0,
    created_at       TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_messages_conv ON messages (conversation_id, id);
"""


def _now() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


class ChatStore:
    def __init__(self, path: Optional[Path] = None) -> None:
        self.path = Path(path) if path else DB_PATH
        ensure_dir(self.path.parent)
        self.initialize()

    # ------------------------------------------------------------------ 基建
    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.path), timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def initialize(self) -> None:
        with self._conn() as conn:
            conn.executescript(SCHEMA)

    # ------------------------------------------------------------------ 供应商
    def list_providers(self) -> List[Provider]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT p.*, (SELECT COUNT(*) FROM provider_models m WHERE m.provider_id = p.id) "
                "AS model_count FROM providers p ORDER BY p.created_at"
            ).fetchall()
        return [self._provider(row) for row in rows]

    def get_provider(self, provider_id: str) -> Optional[Provider]:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT p.*, (SELECT COUNT(*) FROM provider_models m WHERE m.provider_id = p.id) "
                "AS model_count FROM providers p WHERE p.id = ?",
                (provider_id,),
            ).fetchone()
        return self._provider(row) if row else None

    @staticmethod
    def _provider(row: sqlite3.Row) -> Provider:
        data = dict(row)
        return Provider(
            id=data.get("id", ""),
            name=data.get("name", ""),
            protocol=data.get("protocol", "openai"),
            base_url=data.get("base_url", ""),
            # 解密失败（换机器）就是空，界面会提示重新填 key
            api_key=secret.decrypt(data.get("encrypted_api_key")),
            enabled=bool(data.get("enabled", 1)),
            status=data.get("status", "untested"),
            last_error=data.get("last_error", ""),
            last_tested_at=data.get("last_tested_at", ""),
            last_synced_at=data.get("last_synced_at", ""),
            model_count=int(data.get("model_count") or 0),
        )

    def save_provider(self, provider: Provider) -> Provider:
        """新建或更新。``api_key`` 为空 = 保持原值（界面只显示掩码）。"""
        now = _now()
        with self._conn() as conn:
            existing = conn.execute(
                "SELECT id, encrypted_api_key FROM providers WHERE id = ?", (provider.id,)
            ).fetchone() if provider.id else None
            if existing:
                token = (
                    secret.encrypt(provider.api_key)
                    if provider.api_key else existing["encrypted_api_key"]
                )
                conn.execute(
                    "UPDATE providers SET name=?, protocol=?, base_url=?, encrypted_api_key=?, "
                    "enabled=?, updated_at=? WHERE id=?",
                    (provider.name.strip(), provider.protocol, provider.base_url.rstrip("/"),
                     token, 1 if provider.enabled else 0, now, provider.id),
                )
                # 注意：不能在同一个 with 里 get_provider —— 事务还没提交，
                # 另一条连接读到的是旧行（这个坑真踩过：改名保存后列表还是旧名）。
                saved_id = provider.id
            else:
                provider.id = provider.id or uuid.uuid4().hex[:12]
                conn.execute(
                    "INSERT INTO providers (id, name, protocol, base_url, auth_type, "
                    "encrypted_api_key, enabled, status, created_at, updated_at) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (provider.id, provider.name.strip(), provider.protocol,
                     provider.base_url.rstrip("/"), "bearer",
                     secret.encrypt(provider.api_key), 1 if provider.enabled else 0,
                     "untested", now, now),
                )
                saved_id = provider.id
        # 出了 with 才提交，然后再读回（拿到的是最终值）
        return self.get_provider(saved_id) or provider

    def delete_provider(self, provider_id: str) -> None:
        with self._conn() as conn:
            conn.execute("DELETE FROM provider_models WHERE provider_id = ?", (provider_id,))
            conn.execute("DELETE FROM providers WHERE id = ?", (provider_id,))

    def touch_provider(self, provider_id: str, *, status: str, error: str = "",
                       tested: bool = False, synced: bool = False) -> None:
        now = _now()
        sets = ["status = ?", "last_error = ?", "updated_at = ?"]
        params: List[Any] = [status, error[:400], now]
        if tested:
            sets.append("last_tested_at = ?")
            params.append(now)
        if synced:
            sets.append("last_synced_at = ?")
            params.append(now)
        params.append(provider_id)
        with self._conn() as conn:
            conn.execute(f"UPDATE providers SET {', '.join(sets)} WHERE id = ?", tuple(params))

    # ------------------------------------------------------------------ 模型
    def upsert_models(self, provider_id: str, models: Iterable[Dict[str, str]]) -> int:
        """把拉到的模型写进去，并保留用户手动改过的启用状态。"""
        now = _now()
        seen: List[str] = []
        with self._conn() as conn:
            for item in models:
                model_id = str(item.get("model_id") or "").strip()
                if not model_id:
                    continue
                seen.append(model_id)
                exists = conn.execute(
                    "SELECT id FROM provider_models WHERE provider_id = ? AND model_id = ?",
                    (provider_id, model_id),
                ).fetchone()
                if exists:
                    conn.execute(
                        "UPDATE provider_models SET display_name=?, available=1, "
                        "last_seen_at=? WHERE id=?",
                        (item.get("display_name") or model_id, now, exists["id"]),
                    )
                else:
                    conn.execute(
                        "INSERT INTO provider_models (id, provider_id, model_id, display_name, "
                        "enabled, available, last_seen_at, created_at) VALUES (?,?,?,?,1,1,?,?)",
                        (uuid.uuid4().hex[:12], provider_id, model_id,
                         item.get("display_name") or model_id, now, now),
                    )
            # 这次没拉到的标成不可用（不删，用户可能只是临时没权限）
            if seen:
                placeholders = ",".join("?" for _ in seen)
                conn.execute(
                    f"UPDATE provider_models SET available = 0 WHERE provider_id = ? "
                    f"AND model_id NOT IN ({placeholders})",
                    (provider_id, *seen),
                )
        return len(seen)

    def list_models(self, provider_id: str = "", query: str = "") -> List[ModelInfo]:
        sql = ("SELECT m.*, p.name AS provider_name FROM provider_models m "
               "JOIN providers p ON p.id = m.provider_id WHERE 1 = 1")
        params: List[Any] = []
        if provider_id:
            sql += " AND m.provider_id = ?"
            params.append(provider_id)
        if query:
            sql += " AND (m.model_id LIKE ? OR m.display_name LIKE ?)"
            like = f"%{query}%"
            params.extend([like, like])
        sql += " ORDER BY m.provider_id, m.model_id"
        with self._conn() as conn:
            rows = conn.execute(sql, tuple(params)).fetchall()
        out: List[ModelInfo] = []
        for row in rows:
            data = dict(row)
            out.append(ModelInfo(
                model_id=data["model_id"], display_name=data.get("display_name") or data["model_id"],
                provider_id=data["provider_id"], provider_name=data.get("provider_name", ""),
                enabled=bool(data.get("enabled", 1)), available=bool(data.get("available", 1)),
            ))
        return out

    def set_model_enabled(self, provider_id: str, model_id: str, enabled: bool) -> None:
        with self._conn() as conn:
            conn.execute(
                "UPDATE provider_models SET enabled = ? WHERE provider_id = ? AND model_id = ?",
                (1 if enabled else 0, provider_id, model_id),
            )

    def clear_models(self, provider_id: str) -> None:
        with self._conn() as conn:
            conn.execute("DELETE FROM provider_models WHERE provider_id = ?", (provider_id,))

    # ------------------------------------------------------------------ 会话
    def create_conversation(self, *, title: str, scope: str, context_key: str,
                            provider_id: str, model_id: str) -> Conversation:
        now = _now()
        with self._conn() as conn:
            cursor = conn.execute(
                "INSERT INTO conversations (title, scope, context_key, provider_id, model_id, "
                "created_at, updated_at) VALUES (?,?,?,?,?,?,?)",
                (title[:60], scope, context_key, provider_id, model_id, now, now),
            )
            conv_id = int(cursor.lastrowid)
        return self.get_conversation(conv_id) or Conversation(id=conv_id, title=title)

    def get_conversation(self, conv_id: int) -> Optional[Conversation]:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM conversations WHERE id = ?", (conv_id,)).fetchone()
        if not row:
            return None
        data = dict(row)
        return Conversation(
            id=data["id"], title=data.get("title", ""), scope=data.get("scope", "set"),
            context_key=data.get("context_key", ""), provider_id=data.get("provider_id", ""),
            model_id=data.get("model_id", ""), created_at=data.get("created_at", ""),
            updated_at=data.get("updated_at", ""),
        )

    def list_conversations(self, limit: int = 100) -> List[Conversation]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM conversations ORDER BY updated_at DESC, id DESC LIMIT ?", (limit,)
            ).fetchall()
        return [Conversation(
            id=row["id"], title=row["title"], scope=row["scope"],
            context_key=row["context_key"], provider_id=row["provider_id"],
            model_id=row["model_id"], created_at=row["created_at"], updated_at=row["updated_at"],
        ) for row in rows]

    def update_conversation(self, conv_id: int, **fields: Any) -> None:
        allowed = {"title", "scope", "context_key", "provider_id", "model_id"}
        sets = [(key, value) for key, value in fields.items() if key in allowed]
        if not sets:
            return
        assignments = ", ".join(f"{key} = ?" for key, _ in sets)
        params = [value for _, value in sets] + [_now(), conv_id]
        with self._conn() as conn:
            conn.execute(f"UPDATE conversations SET {assignments}, updated_at = ? WHERE id = ?",
                         tuple(params))

    def delete_conversation(self, conv_id: int) -> None:
        with self._conn() as conn:
            conn.execute("DELETE FROM messages WHERE conversation_id = ?", (conv_id,))
            conn.execute("DELETE FROM conversations WHERE id = ?", (conv_id,))

    # ------------------------------------------------------------------ 消息
    def add_message(self, conv_id: int, message: ChatMessage) -> int:
        now = message.created_at or _now()
        import json

        citations = json.dumps(
            [c.to_dict() for c in message.citations], ensure_ascii=False
        ) if message.citations else "[]"
        with self._conn() as conn:
            cursor = conn.execute(
                "INSERT INTO messages (conversation_id, role, content, citations, llm_model, "
                "elapsed_s, created_at) VALUES (?,?,?,?,?,?,?)",
                (conv_id, message.role, message.content, citations,
                 message.llm_model, 0.0, now),
            )
            conn.execute("UPDATE conversations SET updated_at = ? WHERE id = ?", (now, conv_id))
            return int(cursor.lastrowid)

    def list_messages(self, conv_id: int, limit: int = 200) -> List[ChatMessage]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM messages WHERE conversation_id = ? ORDER BY id LIMIT ?",
                (conv_id, limit),
            ).fetchall()
        import json

        out: List[ChatMessage] = []
        for row in rows:
            try:
                raw = json.loads(row["citations"] or "[]")
            except json.JSONDecodeError:
                raw = []
            out.append(ChatMessage(
                role=row["role"], content=row["content"],
                citations=[Citation.from_dict(item) for item in raw if isinstance(item, dict)],
                llm_model=row["llm_model"], created_at=row["created_at"],
            ))
        return out
