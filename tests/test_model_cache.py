"""模型缓存检测 / 预下载工具 / 直链下载参数校验（都不联网）。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from services.download.service import DownloadOptions, VideoDownloadJob  # noqa: E402
from services.transcribe.engine import (  # noqa: E402
    MODEL_SIZE_MB,
    ensure_model,
    is_model_cached,
    model_dir,
    model_repo,
)
from tools import fetch_models  # noqa: E402


def _fake_model(root: Path, size: str = "small") -> Path:
    snapshot = model_dir(size, root) / "snapshots" / "abc123"
    snapshot.mkdir(parents=True)
    (snapshot / "model.bin").write_bytes(b"not-a-real-model")
    return snapshot


def test_cache_detection(tmp_path):
    assert not is_model_cached("small", tmp_path)
    _fake_model(tmp_path)
    assert is_model_cached("small", tmp_path)
    assert not is_model_cached("base", tmp_path)
    assert model_repo("small") == "Systran/faster-whisper-small"
    assert MODEL_SIZE_MB["small"] >= 400


def test_ensure_model_returns_cache_without_network(tmp_path):
    snapshot = _fake_model(tmp_path)
    called = []

    # 已缓存时不该 import huggingface_hub，更不该联网
    result = ensure_model("small", tmp_path, on_event=called.append)
    assert result == model_dir("small", tmp_path)
    assert called and "已" in called[0]
    assert snapshot.exists()


def test_fetch_models_listing(tmp_path, capsys):
    _fake_model(tmp_path, "small")
    code = fetch_models.main(["--dir", str(tmp_path)])
    output = capsys.readouterr().out
    assert code == 0
    assert "small" in output and "已缓存" in output
    assert "base" in output and "未下载" in output


def test_direct_download_rejects_non_http_url():
    outcome = VideoDownloadJob(DownloadOptions(url="ftp://example.com/a.mp4")).run()
    assert not outcome.ok
    assert "http" in outcome.error
