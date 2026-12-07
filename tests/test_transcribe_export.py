"""转写落盘：来源目录、汇总合并、原文列、保留音频同目录。"""

from __future__ import annotations

import csv
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from services.transcribe.export import CSV_HEADER, export_transcripts, standalone_dir  # noqa: E402
from services.transcribe.models import Segment, Transcript  # noqa: E402
from services.transcribe.service import TranscribeOptions, TranscribeService  # noqa: E402
from services.transcribe.store import TranscriptStore  # noqa: E402


def _transcript(aweme_id: str, title: str, text: str) -> Transcript:
    return Transcript(
        aweme_id=aweme_id, title=title, author="作者", duration_s=60.0,
        text=text, segments=[Segment(0.0, 60.0, text)],
        stats={"chars": len(text)},
    )


def test_csv_has_full_text_column(tmp_path):
    store = TranscriptStore(tmp_path / "t")
    store.save(_transcript("111", "第一条", "这是完整原文，用来验证 CSV 里的原文列。"))
    root, count = export_transcripts(["111"], store=store, out_root=tmp_path / "out")

    assert count == 1
    assert root == tmp_path / "out"
    with (root / "转写汇总.csv").open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.reader(handle))
    assert rows[0] == CSV_HEADER
    assert rows[0][-1] == "原文"
    assert rows[1][0] == "111"
    assert rows[1][-1] == "这是完整原文，用来验证 CSV 里的原文列。"
    # 每条的 TXT 也带原文
    txt = next(root.glob("111_*.txt")).read_text(encoding="utf-8")
    assert "【原文】" in txt and "这是完整原文" in txt


def test_csv_merges_previous_runs(tmp_path):
    store = TranscriptStore(tmp_path / "t")
    store.save(_transcript("111", "第一条", "原文一"))
    store.save(_transcript("222", "第二条", "原文二"))
    root = tmp_path / "out"

    export_transcripts(["111"], store=store, out_root=root)
    store.save(_transcript("333", "第三条", "原文三"))
    export_transcripts(["222", "333"], store=store, out_root=root)

    with (root / "转写汇总.csv").open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.reader(handle))
    ids = [row[0] for row in rows[1:]]
    assert ids == ["111", "222", "333"]  # 旧行没被冲掉，也没有重复
    assert rows[1][-1] == "原文一"


def test_output_dir_follows_origin(tmp_path):
    origin = tmp_path / "宁夏博物馆"
    options = TranscribeOptions(aweme_ids=["1"], out_root=origin)
    assert options.output_dir == origin / "转写"
    assert options.output_dir.is_dir()

    standalone = TranscribeOptions(aweme_ids=["1"])
    assert standalone.output_dir == standalone_dir()


def test_keep_audio_targets_output_dir(tmp_path):
    """不实际跑模型：只验目录推导，避免把 20MB 音频读进来。"""
    options = TranscribeOptions(aweme_ids=["1"], keep_audio=True, out_root=tmp_path / "博主")
    assert options.output_dir.name == "转写"
    assert options.output_dir.parent.name == "博主"


def test_service_uses_out_root_for_local_video(tmp_path):
    """来源目录里的 视频/ 应被优先复用，而不是再去公共「视频下载」找。"""
    root = tmp_path / "宁夏博物馆"
    video_dir = root / "视频"
    video_dir.mkdir(parents=True)
    video = video_dir / "111_标题.mp4"
    video.write_bytes(b"x" * 16)

    service = TranscribeService(store=TranscriptStore(tmp_path / "t"))
    service._out_root = root
    assert service._local_video("111") == video
