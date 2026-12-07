"""取音频：从详情数据里挑一条能用的直链，下载下来，必要时转成 16k 单声道 wav。

几个坑（都在真实数据上撞过）：

* **直链带时效签名**：``play_addr`` 的 URL 里那段路径就是签名，几小时后失效，
  所以"边取边下"，绝不缓存链接。
* **要带 Referer**：不带 ``https://www.douyin.com/`` 会被 CDN 直接 403。
* **原声 ≠ 口播**：``music.play_url`` 是"原声"，很多号的原声其实是配乐，
  转出来是歌词。所以默认走 ``play_addr``（视频音轨），原声只当兜底/可选项。
* **图文作品没有视频音轨**，只有配乐 —— 直接说明，不要当失败重试。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable, List, Optional

import httpx

from utils.logger import get_logger

log = get_logger("douyin_transcribe")

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/157.0.0.0 Safari/537.36"
)
CHUNK = 1024 * 256
#: 小于这个体积基本是错误页/空响应，别拿去转写
MIN_BYTES = 8 * 1024


class AudioError(Exception):
    """取音频失败（可读的原因）。"""


@dataclass
class AudioSource:
    url: str
    #: ``mp4`` = 视频音轨；``music`` = 原声直链
    kind: str = "mp4"

    @property
    def label(self) -> str:
        return "视频音轨" if self.kind == "mp4" else "原声直链"


def _urls(node) -> List[str]:
    """兼容 ``{"url_list": [...]}`` / ``["..."]`` 两种写法。"""
    if isinstance(node, dict):
        urls = node.get("url_list") or []
    elif isinstance(node, list):
        urls = node
    else:
        urls = []
    return [str(u) for u in urls if isinstance(u, str) and u.startswith("http")]


def resolve_sources(aweme: dict, prefer: str = "mp4") -> List[AudioSource]:
    """按优先级给出候选音频直链。``prefer`` = ``mp4`` / ``music``。"""
    video_urls = _urls((aweme.get("video") or {}).get("play_addr"))
    # 多码率里也能挑：低码率下得更快，音轨内容一样
    for rate in (aweme.get("video") or {}).get("bit_rate") or []:
        if isinstance(rate, dict):
            video_urls.extend(_urls(rate.get("play_addr")))

    music_urls = _urls((aweme.get("music") or {}).get("play_url"))
    if not music_urls:
        music_urls = _urls((aweme.get("music") or {}).get("play_url_h265"))

    if prefer == "music":
        ordered = [AudioSource(u, "music") for u in music_urls] + \
                  [AudioSource(u, "mp4") for u in video_urls]
    else:
        ordered = [AudioSource(u, "mp4") for u in video_urls] + \
                  [AudioSource(u, "music") for u in music_urls]

    # 去重但保序
    seen: set[str] = set()
    unique: List[AudioSource] = []
    for item in ordered:
        if item.url not in seen:
            seen.add(item.url)
            unique.append(item)
    return unique


def media_duration(path: Path) -> float:
    """媒体时长（秒）。用 PyAV 读容器头，不用起子进程。"""
    try:
        import av

        with av.open(str(path)) as container:
            if container.duration:
                return float(container.duration) / 1_000_000.0
    except Exception:  # noqa: BLE001 —— 读不出来就返回 0，交给上层兜底
        return 0.0
    return 0.0


def download(
    url: str,
    target: Path,
    *,
    referer: str = "https://www.douyin.com/",
    should_stop: Optional[Callable[[], bool]] = None,
    timeout_s: float = 120.0,
) -> int:
    """流式下载一条直链到 ``target``，返回字节数。"""
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_suffix(target.suffix + ".part")
    headers = {
        "user-agent": UA,
        "referer": referer,
        "accept": "*/*",
        "accept-language": "zh-CN,zh;q=0.9",
        "range": "bytes=0-",
    }
    try:
        with httpx.Client(timeout=timeout_s, follow_redirects=True) as client:
            with client.stream("GET", url, headers=headers) as resp:
                if resp.status_code not in (200, 206):
                    raise AudioError(f"HTTP {resp.status_code}")
                written = 0
                with open(part, "wb") as handle:
                    for chunk in resp.iter_bytes(CHUNK):
                        if should_stop and should_stop():
                            raise AudioError("用户已停止")
                        if not chunk:
                            continue
                        handle.write(chunk)
                        written += len(chunk)
        if written < MIN_BYTES:
            raise AudioError(f"文件过小（{written} 字节），可能是空响应")
        part.replace(target)
        return written
    except AudioError:
        part.unlink(missing_ok=True)
        raise
    except Exception as exc:  # noqa: BLE001
        part.unlink(missing_ok=True)
        raise AudioError(f"{type(exc).__name__}: {exc}") from exc


def extract_wav(media: Path, wav: Path) -> float:
    """用自带 ffmpeg 把任意容器转成 16k 单声道 wav（直接解码失败时的兜底）。"""
    try:
        import imageio_ffmpeg
    except ImportError as exc:  # pragma: no cover - 依赖没装时给可读提示
        raise AudioError("没装 imageio-ffmpeg，装一下：pip install imageio-ffmpeg") from exc

    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    wav.parent.mkdir(parents=True, exist_ok=True)
    import subprocess

    cmd = [
        ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
        "-i", str(media), "-vn", "-ac", "1", "-ar", "16000",
        "-f", "wav", str(wav),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    if proc.returncode != 0:
        raise AudioError(f"ffmpeg 失败：{(proc.stderr or '').strip()[:200]}")
    if not wav.exists() or wav.stat().st_size < MIN_BYTES:
        raise AudioError("抽出来的音频是空的（这条可能没有音轨）")
    return media_duration(wav)


def fetch_audio(
    aweme: dict,
    *,
    aweme_id: str,
    work_dir: Path,
    prefer: str = "mp4",
    keep_audio: bool = False,
    should_stop: Optional[Callable[[], bool]] = None,
    on_event: Optional[Callable[[str], None]] = None,
) -> Path:
    """把一条作品的音频落到 ``work_dir``，返回可交给转写引擎的文件路径。

    优先直接下 mp4 / m4a 给引擎解码（faster-whisper 内部就用 PyAV，能直接读容器）；
    真解不出来再走 ffmpeg 转 wav 兜底。
    """
    sources = resolve_sources(aweme, prefer=prefer)
    if not sources:
        raise AudioError("这条作品没有可用的音频直链（图文作品通常只有配图）")

    last_error = ""
    for attempt, source in enumerate(sources[:4], start=1):
        suffix = ".mp4" if source.kind == "mp4" else ".m4a"
        target = work_dir / f"{aweme_id}{suffix}"
        try:
            if on_event:
                on_event(f"   下 {source.label}（第 {attempt} 条直链）…")
            size = download(source.url, target, should_stop=should_stop)
            if on_event:
                on_event(f"   下载完成：{size / 1024 / 1024:.1f} MB")
            # 保留与否由 service 决定：这里只负责把文件弄到本地
            return target
        except AudioError as exc:
            last_error = str(exc)
            log.warning("音频直链失败（%s）：%s", source.kind, exc)
            continue

    raise AudioError(f"音频下载失败（试了 {min(len(sources), 4)} 条直链）：{last_error}")
