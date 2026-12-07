"""批量转写编排：拿详情 → 下音频 → 转写 → 要点 → 落缓存。

和批量下载保持同一套策略（用户已经习惯了）：

* **只开一次浏览器**，``uifid`` 上下文建一次；
* **一条失败不中断**，最后统一报账；
* **已转过的直接复用**，除非勾了"重跑"；
* 风控/登录态问题**立刻停**（继续跑只会一路 403）。

音频文件默认**不保留**：转写完就删。要留就在选项里打开 ``keep_audio``。
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, List, Optional

from core.api import ApiError, DouyinApi, RiskControlError, SessionExpiredError
from core.browser import BrowserSession, launch
from core.login import LoginError, snapshot_status
from services.blogger.models import VideoItem
from services.transcribe.audio import (
    AudioError,
    extract_wav,
    fetch_audio,
    media_duration,
)
from services.transcribe.engine import EngineError, create_engine
from services.transcribe.models import (
    Segment,
    TranscribeItem,
    TranscribeReport,
    Transcript,
)
from services.transcribe.store import TranscriptStore
from services.transcribe.summary import SummaryError, SummaryService
from utils.logger import get_logger
from utils.paths import DATA_DIR, EXPORT_DIR, ensure_dir

log = get_logger("douyin_transcribe")

#: 下载/转写用的临时目录（默认不保留，转完即删）
AUDIO_DIR = DATA_DIR / "audio"
#: 模型缓存目录
MODEL_DIR = DATA_DIR / "models"
#: 已经下载过的视频放这儿，转写时优先复用，避免再下一遍
DOWNLOAD_DIR = EXPORT_DIR / "视频下载"

OnEvent = Optional[Callable[[str], None]]
OnItem = Optional[Callable[[TranscribeItem], None]]
ShouldStop = Optional[Callable[[], bool]]


@dataclass
class TranscribeOptions:
    aweme_ids: List[str]
    model: str = "small"
    audio_source: str = "mp4"
    autosummary: bool = True
    force: bool = False
    keep_audio: bool = False
    headless: bool = True
    min_interval: float = 1.2
    #: 这次转写属于谁：博主目录 / 搜索目录；空 = 音频转写页独立转
    out_root: Optional[Path] = None

    @property
    def output_dir(self) -> Path:
        """转写内容（TXT / 汇总 CSV / 保留的音频）落到哪儿。"""
        if self.out_root:
            return ensure_dir(Path(self.out_root) / "转写")
        return ensure_dir(EXPORT_DIR / "音频转写")


class TranscribeService:
    def __init__(
        self,
        *,
        store: Optional[TranscriptStore] = None,
        engine=None,
        summarizer: Optional[SummaryService] = None,
        on_event: OnEvent = None,
        on_item: OnItem = None,
        should_stop: ShouldStop = None,
        work_dir: Optional[Path] = None,
    ) -> None:
        self.store = store or TranscriptStore()
        self.engine = engine
        self.summarizer = summarizer
        self.on_event = on_event
        self.on_item = on_item
        self.should_stop = should_stop
        self.work_dir = Path(work_dir) if work_dir else AUDIO_DIR
        self._out_root: Optional[Path] = None

    # ------------------------------------------------------------------ 基础设施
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

    def _report_item(self, item: TranscribeItem) -> None:
        if self.on_item:
            try:
                self.on_item(item)
            except Exception:  # noqa: BLE001
                pass

    # ------------------------------------------------------------------ 主流程
    def run(self, options: TranscribeOptions) -> TranscribeReport:
        started = time.time()
        report = TranscribeReport()
        ids = [str(x).strip() for x in (options.aweme_ids or []) if str(x).strip()]
        if not ids:
            report.error = "没有要转写的作品 ID"
            self._emit("⛔ 没有要转写的作品")
            return report

        self._out_root = Path(options.out_root) if options.out_root else None

        engine = self.engine or create_engine(
            "local",
            model_size=options.model,
            compute="int8",
            download_root=MODEL_DIR,
        )

        # 全部命中缓存就不用开浏览器了（第二次跑同一批应该瞬间结束）
        pending = []
        for aweme_id in ids:
            cached = self.store.load(aweme_id)
            if cached and not options.force and self._model_matches(cached, options.model):
                item = TranscribeItem(
                    aweme_id=aweme_id, ok=True, cached=True, chars=cached.chars,
                    title=cached.title, warning=(cached.warnings[0] if cached.warnings else ""),
                )
                report.items.append(item)
                self._report_item(item)
                self._emit(f"♻️ 已有转写：{cached.title[:32] or aweme_id}（{cached.chars:,} 字）")
                # 缓存里没要点、这次又要：补一次要点（不需要浏览器）
                if options.autosummary and not cached.has_summary and self.summarizer:
                    self._maybe_summary(cached)
                    self.store.save(cached)
                continue
            pending.append(aweme_id)

        self._emit(
            f"🎧 需要转写 {len(pending)} 条 / 共 {len(ids)} 条"
            f"（模型 {options.model} · 音源 {options.audio_source} · "
            f"{'保留音频' if options.keep_audio else '不保留音频'}）"
        )
        if not pending:
            self._emit(
                f"转写结束：全部命中缓存 {report.cached} 条 · 用时 {time.time() - started:.1f} 秒"
            )
            report.elapsed_s = round(time.time() - started, 1)
            self._save_outputs(ids, options)
            return report

        status = snapshot_status()
        if not status["valid"]:
            report.error = status["reason"]
            self._emit(f"⛔ {status['reason']}，请先扫码登录")
            # 缓存命中的那些仍然算成功
            return report

        session: Optional[BrowserSession] = None
        try:
            self._emit("启动浏览器（建立 uifid 上下文）…")
            session = launch(headless=options.headless)
            api = DouyinApi(session, min_interval=options.min_interval, on_event=self._emit)
            context_ready = False

            for index, aweme_id in enumerate(pending, start=1):
                if self._stopping():
                    report.aborted = True
                    self._emit("⏹ 已停止")
                    break
                self._emit(f"[{index}/{len(pending)}] {aweme_id}")
                item = TranscribeItem(aweme_id=aweme_id)
                try:
                    detail = self._detail(api, aweme_id, context_ready)
                    context_ready = True
                    transcript = self._transcribe_one(
                        aweme_id, detail, engine, options, item
                    )
                    self.store.save(transcript)
                    item.ok = True
                    item.chars = transcript.chars
                    item.title = transcript.title
                    item.warning = transcript.warnings[0] if transcript.warnings else ""
                    self._emit(
                        f"   ✅ {transcript.chars:,} 字 / {item.seconds:.1f} 秒"
                        + (f"（{transcript.stats.get('speed', 0):.1f}x 实时）"
                           if transcript.stats.get("speed") else "")
                    )
                    for warning in transcript.warnings:
                        self._emit(f"   ⚠️ {warning}")
                    if transcript.has_summary:
                        self._emit("   要点：已生成")
                    elif options.autosummary and self.summarizer:
                        self._emit("   要点：未生成（可在界面上单独点「生成要点」）")
                except (RiskControlError, SessionExpiredError) as exc:
                    item.error = exc.message
                    report.aborted = True
                    report.error = exc.message
                    self._emit(f"   ⛔ 被风控/登录态打断：{exc.message}")
                    report.items.append(item)
                    self._report_item(item)
                    break
                except (ApiError, LoginError, AudioError, EngineError) as exc:
                    item.error = str(getattr(exc, "message", exc))
                    self._emit(f"   ⛔ 跳过这条：{item.error}")
                except Exception as exc:  # noqa: BLE001
                    item.error = f"{type(exc).__name__}: {exc}"
                    self._emit(f"   ⛔ 跳过这条：{item.error}")
                    log.exception("转写单条异常：%s", aweme_id)
                report.items.append(item)
                self._report_item(item)

            self._emit(
                f"转写结束：成功 {report.ok} · 复用缓存 {report.cached} · "
                f"失败 {len(report.failed)} · 用时 {time.time() - started:.1f} 秒"
            )
            return report
        except Exception as exc:  # noqa: BLE001
            report.error = f"{type(exc).__name__}: {exc}"
            self._emit(f"⛔ 转写中断：{report.error}")
            log.exception("转写异常")
            return report
        finally:
            if session is not None:
                session.close()
            report.elapsed_s = round(time.time() - started, 1)
            self._save_outputs(ids, options)

    def _save_outputs(self, ids: List[str], options: TranscribeOptions) -> None:
        """把转写内容和（可选的）音频落到来源目录，不用再手动点导出。"""
        try:
            from services.transcribe.export import export_transcripts

            root, count = export_transcripts(ids, store=self.store, out_root=options.output_dir)
            self._emit(f"📁 转写内容已保存：{root}（{count} 条）")
        except FileNotFoundError:
            pass
        except Exception as exc:  # noqa: BLE001 —— 存文件失败不该让整批算失败
            self._emit(f"   ⚠️ 转写内容保存失败：{type(exc).__name__}: {exc}")

    # ------------------------------------------------------------------ 单条
    @staticmethod
    def _model_matches(cached: Transcript, model: str) -> bool:
        """缓存是别的模型转的：默认也复用（文本质量够用），但记一笔。"""
        return not model or cached.model_name in ("", model)

    def _detail(self, api: DouyinApi, aweme_id: str, context_ready: bool) -> dict:
        if not context_ready:
            self._emit("   打开视频页（建立 uifid 上下文）…")
            api.open_video(aweme_id)
        try:
            return api.detail(aweme_id)
        except ApiError:
            if context_ready:
                self._emit("   详情失败，重建上下文后重试一次…")
                api.open_video(aweme_id)
                return api.detail(aweme_id)
            raise

    def _transcribe_one(
        self,
        aweme_id: str,
        detail: dict,
        engine,
        options: TranscribeOptions,
        item: TranscribeItem,
    ) -> Transcript:
        aweme = (detail or {}).get("aweme_detail") or {}
        if not aweme:
            raise ApiError("详情接口没返回作品（可能已删除 / 私密）")

        video = VideoItem.from_aweme(aweme)
        transcript = Transcript(
            aweme_id=aweme_id,
            title=video.desc or "",
            author=video.author_name,
            duration_s=float(video.duration_ms or 0) / 1000.0,
        )

        media = self._local_video(aweme_id)
        reused = media is not None
        if reused:
            self._emit("   本地已有视频，直接抽音轨（不重复下载）")
        else:
            ensure_dir(self.work_dir)
            media = fetch_audio(
                aweme,
                aweme_id=aweme_id,
                work_dir=self.work_dir,
                prefer=options.audio_source,
                keep_audio=options.keep_audio,
                should_stop=self.should_stop,
                on_event=self._emit,
            )
            transcript.audio = {
                "source": options.audio_source,
                "file": media.name,
                "bytes": media.stat().st_size,
            }

        started = time.time()
        last_emit = 0.0

        def on_progress(done: float, total: float) -> None:
            nonlocal last_emit
            now = time.time()
            if now - last_emit < 2.0 and done < total:
                return
            last_emit = now
            ratio = (done / total * 100) if total else 0
            self._emit(f"   转写中… {ratio:.0f}%（{done:.0f}/{total:.0f} 秒）")

        try:
            result = engine.transcribe(media, on_progress=on_progress, should_stop=self.should_stop)
        except EngineError as exc:
            if "用户已停止" in str(exc):
                raise
            # 直接解码失败 → 用 ffmpeg 抽 wav 再试一次（少见，但图文/怪容器会撞上）
            self._emit(f"   直接解码失败（{exc}），改用 ffmpeg 抽音轨重试…")
            wav = media.with_suffix(".wav")
            duration = extract_wav(media, wav)
            result = engine.transcribe(wav, on_progress=on_progress, should_stop=self.should_stop)
            if transcript.duration_s <= 0:
                transcript.duration_s = duration
            if not options.keep_audio:
                wav.unlink(missing_ok=True)

        elapsed = round(time.time() - started, 1)
        item.seconds = elapsed
        if transcript.duration_s <= 0:
            transcript.duration_s = result.duration_s or media_duration(media)

        transcript.text = result.text
        transcript.segments = result.segments or [
            Segment(start=0.0, end=transcript.duration_s, text=result.text)
        ]
        transcript.engine = {
            "name": getattr(engine, "name", "faster-whisper"),
            "model": getattr(engine, "model_size", options.model),
            "compute": getattr(engine, "compute", "int8"),
            "language": result.language or "zh",
        }
        transcript.stats = {
            "chars": transcript.chars,
            "elapsed_s": elapsed,
            "audio_seconds": round(transcript.duration_s, 1),
            "speed": round(transcript.duration_s / elapsed, 1) if elapsed > 0 else 0,
            "created_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        }
        transcript.warnings = quality_warnings(transcript)

        if not options.keep_audio:
            self._cleanup(media, reused=reused)
        elif not reused:
            # 保留音频：和转写文本放同一个目录，找的时候不用到处翻
            target = options.output_dir / media.name
            try:
                if media != target:
                    media.replace(target)
                    transcript.audio["file"] = target.name
            except OSError:
                pass

        if options.autosummary and self.summarizer:
            self._maybe_summary(transcript)
        return transcript

    def _local_video(self, aweme_id: str) -> Optional[Path]:
        """已经下载过的 mp4 直接拿来用，别再下一遍。

        先看本批次的来源目录（博主/搜索的 `视频`），再看公共的「视频下载」。
        """
        roots = []
        if self._out_root:
            roots.append(Path(self._out_root) / "视频")
        roots.append(DOWNLOAD_DIR)
        for root in roots:
            if not root.exists():
                continue
            for path in root.glob(f"*{aweme_id}*.mp4"):
                if path.is_file() and path.stat().st_size > 0:
                    return path
        return None

    def _maybe_summary(self, transcript: Transcript) -> None:
        if not self.summarizer or not transcript.text:
            return
        try:
            summary = self.summarizer.summarize(transcript)
        except SummaryError as exc:
            self._emit(f"   ⚠️ 要点生成失败：{exc}")
            return
        except Exception as exc:  # noqa: BLE001
            self._emit(f"   ⚠️ 要点生成异常：{type(exc).__name__}: {exc}")
            return
        if summary:
            transcript.summary = summary
            self._emit(f"   要点：{summary.get('一句话总结', '')[:40]}")

    @staticmethod
    def _cleanup(media: Path, *, reused: bool) -> None:
        """不保留音频：删掉为转写下载的临时文件（用户自己下载的视频不动）。"""
        if reused:
            return
        try:
            media.unlink(missing_ok=True)
            media.with_suffix(".wav").unlink(missing_ok=True)
        except OSError:
            pass


def quality_warnings(transcript: Transcript) -> List[str]:
    """质量体检：判断"这段音频里到底有没有人说话"。

    三条独立信号，命中一条就提示；**只提示，不删数据** ——
    有的视频确实语速慢，误删比误报更糟。
    """
    warnings: List[str] = []
    if not transcript.text:
        warnings.append("没识别出任何文字（可能纯音乐）")
        return warnings

    rate = transcript.speech_rate
    if transcript.duration_s > 30 and rate < 0.6:
        warnings.append(f"疑似配乐/无口播（{rate:.2f} 字/秒）")

    covered = sum(max(0.0, seg.end - seg.start) for seg in transcript.segments)
    if transcript.duration_s > 60 and covered / transcript.duration_s < 0.35:
        warnings.append("语音很少（大部分时段没有台词）")

    short_texts = [seg.text for seg in transcript.segments if len(seg.text) <= 12]
    if len(short_texts) >= 6 and len(set(short_texts)) <= max(2, len(short_texts) // 3):
        warnings.append("文本高度重复（疑似歌词）")

    return warnings
