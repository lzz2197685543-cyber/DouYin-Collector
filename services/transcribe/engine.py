"""转写引擎。

默认用 ``faster-whisper``（CTranslate2 版 Whisper）：纯 CPU 就能跑，不需要 torch，
模型按需加载一次、进程内复用。云端 ASR 只留接口，没实现 —— 与其写个假的，
不如让它在用的时候明确报"还没接"。

为什么自己不切音频：faster-whisper 内部就用 PyAV 解码，mp4 / m4a 直接喂进去即可，
少一次 ffmpeg 转码、少一次磁盘 IO。只有解码失败（很少见）才退回 ffmpeg 抽 wav。
"""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Callable, Dict, Optional, Tuple

# 国内直连 huggingface.co 经常超时；用户没自己设镜像时默认走 hf-mirror。
# 必须在 import huggingface_hub 之前设置（它在 import 时读一次 HF_ENDPOINT）。
os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")

from services.transcribe.models import EngineResult, Segment
from services.transcribe.text import clean as clean_text
from services.transcribe.text import initial_prompt as zh_prompt
from utils.logger import get_logger

log = get_logger("douyin_transcribe")

OnProgress = Optional[Callable[[float, float], None]]
ShouldStop = Optional[Callable[[], bool]]


class EngineError(Exception):
    """引擎层面的错误（模型下不下来、解码失败等）。"""


#: 进程内复用模型：每条视频都重新加载一次 460MB 的模型能慢到让人放弃
_MODEL_CACHE: Dict[Tuple[str, str, str], object] = {}

#: 各尺寸的下载体积（MB），只用于提示，不参与逻辑
MODEL_SIZE_MB = {
    "tiny": 75, "base": 74, "small": 461, "medium": 1520, "large-v3": 2950,
}


def model_repo(model_size: str) -> str:
    return f"Systran/faster-whisper-{model_size}"


def model_dir(model_size: str, download_root: Path) -> Path:
    return Path(download_root) / f"models--Systran--faster-whisper-{model_size}"


def is_model_cached(model_size: str, download_root: Optional[Path]) -> bool:
    """本地有没有这个模型：看 HF 缓存目录里有没有 model.bin。"""
    return cached_snapshot(model_size, download_root) is not None


def cached_snapshot(model_size: str, download_root: Optional[Path]) -> Optional[Path]:
    """返回可直接交给 faster-whisper 的快照目录。

    打包版把模型解成实体文件放在 ``data/models`` 下，没有 HuggingFace 的
    ``refs``/软链接；直接把快照路径传给 WhisperModel 就不会再去联网解析缓存。
    """
    if not download_root:
        return None
    root = model_dir(model_size, Path(download_root))
    if not root.exists():
        return None
    for snapshot in sorted(root.glob("snapshots/*")):
        if (snapshot / "model.bin").exists():
            return snapshot
    return None


def ensure_model(
    model_size: str,
    download_root: Path,
    *,
    on_event: Optional[Callable[[str], None]] = None,
) -> Path:
    """把模型下到 ``download_root``，返回快照目录。已缓存则直接返回。"""
    root = Path(download_root)
    root.mkdir(parents=True, exist_ok=True)

    def emit(message: str) -> None:
        log.info(message)
        if on_event:
            try:
                on_event(message)
            except Exception:  # noqa: BLE001
                pass

    if is_model_cached(model_size, root):
        emit(f"模型 {model_size} 已在本地缓存：{model_dir(model_size, root)}")
        return model_dir(model_size, root)
    try:
        from huggingface_hub import snapshot_download
    except ImportError as exc:  # pragma: no cover
        raise EngineError(f"没装 huggingface_hub：pip install huggingface_hub") from exc

    size_mb = MODEL_SIZE_MB.get(model_size, 0)
    emit(
        f"开始下载模型 {model_size}（约 {size_mb} MB，镜像 {os.environ.get('HF_ENDPOINT')}）…"
    )
    path = snapshot_download(repo_id=model_repo(model_size), cache_dir=str(root))
    emit(f"模型下载完成：{path}")
    return Path(path)


class LocalWhisperEngine:
    """本地 Whisper。``model_size`` = base / small / medium。"""

    name = "faster-whisper"

    def __init__(
        self,
        model_size: str = "small",
        compute: str = "int8",
        *,
        download_root: Optional[Path] = None,
        language: str = "zh",
    ) -> None:
        self.model_size = model_size or "small"
        self.compute = compute or "int8"
        self.download_root = Path(download_root) if download_root else None
        #: ``zh`` 强制中文；None 让模型自己判
        self.language = language or None

    # ------------------------------------------------------------------ 模型
    def _model(self):
        key = (self.model_size, self.compute, str(self.download_root or ""))
        if key in _MODEL_CACHE:
            return _MODEL_CACHE[key]
        try:
            from faster_whisper import WhisperModel
        except ImportError as exc:  # pragma: no cover
            raise EngineError(
                "没装 faster-whisper：pip install faster-whisper"
            ) from exc

        if self.download_root and not is_model_cached(self.model_size, self.download_root):
            size_mb = MODEL_SIZE_MB.get(self.model_size, 0)
            log.info(
                "模型 %s 不在本地缓存，首次使用要下载约 %s MB（镜像 %s）",
                self.model_size, size_mb, os.environ.get("HF_ENDPOINT"),
            )
        log.info("加载 whisper 模型：%s（%s）…", self.model_size, self.compute)
        started = time.time()
        try:
            snapshot = cached_snapshot(self.model_size, self.download_root)
            source = str(snapshot) if snapshot else self.model_size
            model = WhisperModel(
                source,
                device="cpu",
                compute_type=self.compute,
                download_root=str(self.download_root) if self.download_root else None,
            )
        except Exception as exc:  # noqa: BLE001 —— 多半是模型下载失败
            size_mb = MODEL_SIZE_MB.get(self.model_size, 0)
            cached = is_model_cached(self.model_size, self.download_root)
            reason = "模型文件损坏" if cached else f"需要先下载（约 {size_mb} MB）"
            raise EngineError(
                f"模型加载失败（{self.model_size}）：{reason}\n"
                f"   原始错误：{type(exc).__name__}: {exc}\n"
                f"   下一步：在「音频转写」页点「下载模型」，或运行\n"
                f"     python tools/fetch_models.py {self.model_size}\n"
                f"   （已默认使用镜像 {os.environ.get('HF_ENDPOINT')}）"
            ) from exc
        log.info("模型就绪，用时 %.1f 秒", time.time() - started)
        _MODEL_CACHE[key] = model
        return model

    def preload(self) -> None:
        """提前加载（界面点"准备模型"时用），把首次等待挪到用户预期之内。"""
        self._model()

    # ------------------------------------------------------------------ 转写
    def transcribe(
        self,
        media: Path,
        *,
        on_progress: OnProgress = None,
        should_stop: ShouldStop = None,
        initial_prompt: str = "",
    ) -> EngineResult:
        model = self._model()
        started = time.time()
        prompt = initial_prompt or zh_prompt(self.language)
        try:
            segments_iter, info = model.transcribe(
                str(media),
                language=self.language,
                beam_size=5,
                vad_filter=True,
                vad_parameters={"min_silence_duration_ms": 500},
                # 长音频防"复读"：上一段的文本不去影响下一段
                condition_on_previous_text=False,
                # 明确要简体 + 标点：否则中文常转成繁体、且没有断句
                initial_prompt=prompt or None,
            )
        except Exception as exc:  # noqa: BLE001 —— 解码失败，交给上层用 ffmpeg 兜底
            raise EngineError(f"解码失败：{type(exc).__name__}: {exc}") from exc

        duration = float(getattr(info, "duration", 0.0) or 0.0)
        segments: list[Segment] = []
        texts: list[str] = []
        last_emit = 0.0
        for index, item in enumerate(segments_iter):
            if should_stop and should_stop():
                raise EngineError("用户已停止")
            text = clean_text(item.text or "")
            if not text:
                continue
            segments.append(Segment(start=float(item.start), end=float(item.end), text=text))
            texts.append(text)
            now = time.time()
            if on_progress and (now - last_emit > 0.5 or index % 5 == 0):
                last_emit = now
                try:
                    on_progress(float(item.end), duration)
                except Exception:  # noqa: BLE001
                    pass

        if on_progress and duration > 0:
            try:
                on_progress(duration, duration)
            except Exception:  # noqa: BLE001
                pass

        return EngineResult(
            text=clean_text("".join(texts)),
            segments=segments,
            language=str(getattr(info, "language", "") or ""),
            duration_s=duration,
            elapsed_s=round(time.time() - started, 1),
        )


class CloudEngine:
    """云端 ASR 占位。真接的时候实现 ``transcribe`` 即可，别改调用方。"""

    name = "cloud"

    def __init__(self, model_size: str = "", compute: str = "", **_kwargs) -> None:
        self.model_size = model_size
        self.compute = compute

    def transcribe(self, media: Path, **_kwargs) -> EngineResult:  # pragma: no cover
        raise EngineError(
            "云端 ASR 还没接。先在设置里用「本地 faster-whisper」，"
            "或者把 provider/key 给我，我再把这条实现补上。"
        )


def create_engine(kind: str = "local", *, model_size: str = "small",
                  compute: str = "int8", download_root: Optional[Path] = None,
                  language: str = "zh"):
    """按设置造引擎。以后加云端只在这里分叉。"""
    if (kind or "local").lower().startswith("cloud"):
        return CloudEngine(model_size=model_size, compute=compute)
    return LocalWhisperEngine(
        model_size=model_size, compute=compute,
        download_root=download_root, language=language,
    )
