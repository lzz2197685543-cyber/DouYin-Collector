"""独立输入：音频直链 / 本地音频文件。

这条链路**不碰抖音接口、不开浏览器**——用户从别处拿到 mp3、或者导出的口播，
直接丢进来转文字。所以它和 :class:`TranscribeService` 是两个入口，
只是共用引擎和缓存。

缓存键用内容 sha1 前 12 位：同一个文件反复丢进来不会重复算。
"""

from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, List, Optional

from services.transcribe import audio
from services.transcribe.audio import AudioError, media_duration
from services.transcribe.engine import EngineError
from services.transcribe.models import Transcript
from services.transcribe.service import AUDIO_DIR, OnEvent, ShouldStop, quality_warnings
from services.transcribe.store import TranscriptStore
from services.transcribe.summary import SummaryError, SummaryService
from utils.logger import get_logger
from utils.paths import ensure_dir

log = get_logger("douyin_transcribe")


@dataclass
class DirectItem:
    """一条"直接给的音频"的转写结果。"""

    name: str = ""
    key: str = ""
    ok: bool = False
    chars: int = 0
    error: str = ""
    transcript: Optional[Transcript] = None


class DirectTranscriber:
    def __init__(
        self,
        engine,
        *,
        store: Optional[TranscriptStore] = None,
        summarizer: Optional[SummaryService] = None,
        on_event: OnEvent = None,
        should_stop: ShouldStop = None,
        work_dir: Optional[Path] = None,
        autosummary: bool = False,
        out_dir: Optional[Path] = None,
        keep_audio: bool = False,
    ) -> None:
        self.engine = engine
        self.store = store or TranscriptStore()
        self.summarizer = summarizer
        self.on_event = on_event
        self.should_stop = should_stop
        self.work_dir = Path(work_dir) if work_dir else AUDIO_DIR
        self.autosummary = autosummary
        self.out_dir = Path(out_dir) if out_dir else None
        self.keep_audio = keep_audio

    # ------------------------------------------------------------------ 小工具
    def _emit(self, text: str) -> None:
        log.info(text)
        if self.on_event:
            try:
                self.on_event(text)
            except Exception:  # noqa: BLE001
                pass

    def _stopping(self) -> bool:
        try:
            return bool(self.should_stop and self.should_stop())
        except Exception:  # noqa: BLE001
            return False

    # ------------------------------------------------------------------ 主流程
    def run(self, items: List[str], *, kind: str = "file") -> List[DirectItem]:
        results: List[DirectItem] = []
        ensure_dir(self.work_dir)
        total = len(items)
        for index, raw in enumerate(items, start=1):
            if self._stopping():
                self._emit("⏹ 已停止")
                break
            raw = str(raw).strip()
            if not raw:
                continue
            name = raw if kind == "file" else raw.rsplit("/", 1)[-1][:40]
            self._emit(f"[{index}/{total}] {name}")
            item = DirectItem(name=name)
            media: Optional[Path] = None
            try:
                if kind == "url":
                    digest = hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]
                    item.key = f"audio_{digest}"
                    suffix = ".m4a" if ".m4a" in raw.lower() else ".mp3"
                    media = self.work_dir / f"{item.key}{suffix}"
                    audio.download(raw, media, should_stop=self.should_stop)
                else:
                    media = Path(raw)
                    if not media.exists():
                        raise AudioError(f"文件不存在：{media}")
                    item.key = "audio_" + hashlib.sha1(
                        media.read_bytes()[: 1_000_000]
                    ).hexdigest()[:12]
                    name = media.name

                cached = self.store.load(item.key)
                if cached is not None:
                    item.ok = True
                    item.chars = cached.chars
                    item.transcript = cached
                    self._emit(f"   ♻️ 已有转写：{cached.chars:,} 字")
                    results.append(item)
                    continue

                started = time.time()
                result = self.engine.transcribe(media, should_stop=self.should_stop)
                transcript = Transcript(
                    aweme_id=item.key,
                    title=media.name if kind == "file" else item.name,
                    author="（本地音频）" if kind == "file" else "（音频直链）",
                    duration_s=result.duration_s or media_duration(media),
                    text=result.text,
                    segments=result.segments,
                    engine={
                        "name": getattr(self.engine, "name", "faster-whisper"),
                        "model": getattr(self.engine, "model_size", "small"),
                        "compute": getattr(self.engine, "compute", "int8"),
                        "language": result.language or "zh",
                    },
                    stats={
                        "chars": len(result.text),
                        "elapsed_s": round(time.time() - started, 1),
                        "created_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                    },
                )
                transcript.warnings = quality_warnings(transcript)
                if self.autosummary and self.summarizer:
                    try:
                        transcript.summary = self.summarizer.summarize(transcript)
                    except SummaryError as exc:
                        self._emit(f"   ⚠️ 要点生成失败：{exc}")
                self.store.save(transcript)
                item.ok = True
                item.chars = transcript.chars
                item.transcript = transcript
                self._emit(f"   ✅ {transcript.chars:,} 字")
            except (AudioError, EngineError) as exc:
                item.error = str(exc)
                self._emit(f"   ⛔ {item.error}")
            except Exception as exc:  # noqa: BLE001
                item.error = f"{type(exc).__name__}: {exc}"
                self._emit(f"   ⛔ {item.error}")
                log.exception("独立音频转写异常")
            finally:
                if kind == "url" and media is not None:
                    if self.keep_audio and item.ok:
                        try:
                            target = self._output_dir() / media.name
                            ensure_dir(target.parent)
                            if media != target:
                                media.replace(target)
                        except OSError as exc:  # noqa: BLE001
                            self._emit(f"   ⚠️ 音频保存失败：{exc}")
                    media.unlink(missing_ok=True)
            results.append(item)

        ok = sum(1 for item in results if item.ok)
        self._emit(f"完成：成功 {ok} · 失败 {len(results) - ok}")
        self._save_outputs(results)
        return results

    def _output_dir(self) -> Path:
        if self.out_dir is not None:
            return ensure_dir(self.out_dir)
        from services.transcribe.export import standalone_dir

        return standalone_dir()

    def _save_outputs(self, results: List[DirectItem]) -> None:
        keys = [item.key for item in results if item.ok and item.key]
        if not keys:
            return
        try:
            from services.transcribe.export import export_transcripts

            root, count = export_transcripts(keys, store=self.store, out_root=self._output_dir())
            self._emit(f"📁 转写内容已保存：{root}（{count} 条）")
        except FileNotFoundError:
            pass
        except Exception as exc:  # noqa: BLE001
            self._emit(f"   ⚠️ 转写内容保存失败：{type(exc).__name__}: {exc}")
