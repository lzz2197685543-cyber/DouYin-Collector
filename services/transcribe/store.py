"""转写缓存的读写。

一个作品一个 JSON：``data/transcripts/<aweme_id>.json``。
写的时候先写 ``.tmp`` 再 ``os.replace`` —— 转写中途被关掉也不会留下半截文件
（首页读到一个坏 JSON 会让整个列表打不开）。
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Dict, Iterable, List, Optional

from services.transcribe.models import Transcript
from utils.logger import get_logger
from utils.paths import DATA_DIR, ensure_dir

log = get_logger("douyin_transcribe")


class TranscriptStore:
    def __init__(self, root: Optional[Path] = None) -> None:
        self.root = Path(root) if root else (DATA_DIR / "transcripts")

    # ------------------------------------------------------------------ 路径
    def path(self, aweme_id: str) -> Path:
        return self.root / f"{aweme_id}.json"

    def exists(self, aweme_id: str) -> bool:
        return self.path(aweme_id).exists()

    # ------------------------------------------------------------------ 读写
    def load(self, aweme_id: str) -> Optional[Transcript]:
        path = self.path(aweme_id)
        if not path.exists():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            # 坏了就当没转写过，重跑一次比报错友好
            log.warning("转写缓存损坏，忽略：%s（%s）", path.name, exc)
            return None
        if not isinstance(data, dict):
            return None
        try:
            return Transcript.from_dict(data)
        except (TypeError, ValueError) as exc:
            log.warning("转写缓存字段异常，忽略：%s（%s）", path.name, exc)
            return None

    def save(self, transcript: Transcript) -> Path:
        ensure_dir(self.root)
        path = self.path(transcript.aweme_id)
        tmp = path.with_suffix(".json.tmp")
        payload = json.dumps(transcript.to_dict(), ensure_ascii=False, indent=1)
        tmp.write_text(payload, encoding="utf-8")
        os.replace(tmp, path)
        return path

    def delete(self, aweme_id: str) -> bool:
        path = self.path(aweme_id)
        if path.exists():
            path.unlink()
            return True
        return False

    def clear(self) -> int:
        count = 0
        for path in self.root.glob("*.json") if self.root.exists() else []:
            path.unlink(missing_ok=True)
            count += 1
        return count

    # ------------------------------------------------------------------ 列表
    def ids(self) -> List[str]:
        if not self.root.exists():
            return []
        return sorted(path.stem for path in self.root.glob("*.json"))

    def load_many(self, aweme_ids: Optional[Iterable[str]] = None) -> List[Transcript]:
        """按给定 ID 顺序读；给 None 就读全部。"""
        wanted = list(aweme_ids) if aweme_ids is not None else self.ids()
        out: List[Transcript] = []
        for aweme_id in wanted:
            item = self.load(str(aweme_id))
            if item is not None:
                out.append(item)
        return out

    def index(self) -> Dict[str, Transcript]:
        return {item.aweme_id: item for item in self.load_many()}
