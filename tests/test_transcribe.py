"""音频转写的单元测试：不碰网络、不碰浏览器、不真的跑模型。

真模型跑一次要几十秒，不适合放进 CI；这里用假引擎验证"编排逻辑"：
缓存复用、失败隔离、质量告警、要点容错、导出。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from services.transcribe.audio import AudioSource, resolve_sources  # noqa: E402
from services.transcribe.direct import DirectTranscriber  # noqa: E402
from services.transcribe.engine import LocalWhisperEngine  # noqa: E402
from services.transcribe.export import export_transcripts  # noqa: E402
from services.transcribe.models import (  # noqa: E402
    EngineResult,
    Segment,
    Transcript,
)
from services.transcribe.service import quality_warnings  # noqa: E402
from services.transcribe.store import TranscriptStore  # noqa: E402
from services.transcribe.summary import SummaryService, parse_summary  # noqa: E402


# ---------------------------------------------------------------- 音频直链
def test_resolve_sources_prefers_mp4_then_music():
    aweme = {
        "video": {"play_addr": {"url_list": ["https://v/1.mp4", "https://v/2.mp4"]}},
        "music": {"play_url": {"url_list": ["https://m/1.mp3"]}},
    }
    sources = resolve_sources(aweme, "mp4")
    assert [s.kind for s in sources] == ["mp4", "mp4", "music"]

    sources = resolve_sources(aweme, "music")
    assert sources[0].kind == "music"
    assert sources[0].url == "https://m/1.mp3"


def test_resolve_sources_dedupes_and_handles_empty():
    aweme = {
        "video": {"play_addr": {"url_list": ["https://v/1.mp4"]},
                  "bit_rate": [{"play_addr": {"url_list": ["https://v/1.mp4"]}}]},
    }
    assert len(resolve_sources(aweme)) == 1
    assert resolve_sources({}) == []
    assert resolve_sources({"video": {"play_addr": {"url_list": []}}}) == []


def test_audio_source_label():
    assert AudioSource("https://x", "mp4").label == "视频音轨"
    assert AudioSource("https://x", "music").label == "原声直链"


# ---------------------------------------------------------------- 缓存
def _transcript(aweme_id="7600000000000000001", text="这是测试文本"):
    return Transcript(
        aweme_id=aweme_id, title="标题", author="作者", duration_s=60.0,
        text=text,
        segments=[Segment(0.0, 5.0, text)],
        engine={"model": "small"},
        stats={"chars": len(text)},
    )


def test_store_roundtrip_and_delete(tmp_path):
    store = TranscriptStore(tmp_path / "t")
    item = _transcript()
    store.save(item)
    loaded = store.load(item.aweme_id)
    assert loaded is not None
    assert loaded.text == item.text
    assert loaded.chars == len(item.text)
    assert store.exists(item.aweme_id)
    assert store.ids() == [item.aweme_id]
    assert store.delete(item.aweme_id) is True
    assert store.load(item.aweme_id) is None


def test_store_ignores_broken_json(tmp_path):
    store = TranscriptStore(tmp_path / "t")
    path = store.path("123")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{ 坏掉的", encoding="utf-8")
    assert store.load("123") is None  # 坏文件当没有，不抛


def test_transcript_metrics():
    item = Transcript(aweme_id="1", duration_s=60.0, text="一" * 90,
                      segments=[Segment(0, 30, "一" * 30)])
    assert item.speech_rate == pytest.approx(1.5)
    assert item.model_name == ""
    assert item.has_summary is False
    item.summary = {"一句话总结": "总结一下这句", "要点": ["第一条", "第二条"]}
    assert item.has_summary is True
    assert item.summary_brief() == "总结一下这句"
    assert item.points_text() == "第一条 / 第二条"


def test_transcript_dict_roundtrip():
    item = _transcript()
    item.summary = {"要点": ["a", "b"]}
    again = Transcript.from_dict(json.loads(json.dumps(item.to_dict())))
    assert again.aweme_id == item.aweme_id
    assert again.summary == item.summary
    assert again.segments[0].end == 5.0


# ---------------------------------------------------------------- 质量体检
def test_quality_warnings_music_only():
    item = Transcript(aweme_id="1", duration_s=120.0, text="")
    assert "没识别出任何文字" in quality_warnings(item)[0]


def test_quality_warnings_low_speech_rate():
    item = Transcript(aweme_id="1", duration_s=120.0, text="短" * 20,
                      segments=[Segment(0, 120, "短" * 20)])
    assert any("疑似配乐" in text for text in quality_warnings(item))


def test_quality_warnings_repeated_lyrics():
    segments = [Segment(i * 5, i * 5 + 5, "啦啦啦") for i in range(10)]
    item = Transcript(aweme_id="1", duration_s=100.0, text="啦" * 300, segments=segments)
    assert any("重复" in text for text in quality_warnings(item))


# ---------------------------------------------------------------- 引擎（假模型）
class _FakeInfo:
    duration = 60.0
    language = "zh"


class _FakeSegment:
    def __init__(self, start, end, text):
        self.start, self.end, self.text = start, end, text


class _FakeModel:
    def transcribe(self, _path, **kwargs):
        assert kwargs["vad_filter"] is True
        assert kwargs["condition_on_previous_text"] is False
        assert "简体" in (kwargs["initial_prompt"] or "")
        return iter([_FakeSegment(0.0, 3.0, "結算兩千元"), _FakeSegment(3.0, 6.0, " 好")]), _FakeInfo()


def test_text_clean_normalizes_punctuation():
    from services.transcribe.text import clean

    assert clean("你好﹐世界 ﹒") == "你好，世界。"
    assert clean("第一 ﹑ 第二") == "第一、第二"
    assert clean("中文 空格 之间") == "中文空格之间"
    assert clean("结算2000元,来,给你们") == "结算2000元，来，给你们"
    # 英文/数字之间的半角标点不动
    assert clean("use v1.2, ok") == "use v1.2, ok"
    assert clean("") == ""


def test_engine_transcribes_and_simplifies(monkeypatch):
    import services.transcribe.engine as engine_mod

    engine = LocalWhisperEngine("small", "int8")
    monkeypatch.setattr(engine, "_model", lambda: _FakeModel())
    result = engine.transcribe(Path("x.mp4"))
    assert isinstance(result, EngineResult)
    assert result.duration_s == 60.0
    assert "结算两千元" in result.text  # 繁体已转简体
    assert result.segments[0].text == "结算两千元"
    assert result.elapsed_s >= 0


# ---------------------------------------------------------------- 要点
def test_parse_summary_strips_fence_and_prose():
    raw = '好的，以下是结果：\n```json\n{"一句话总结": "省三万", "要点": ["a", "b"]}\n```'
    parsed = parse_summary(raw)
    assert parsed["一句话总结"] == "省三万"
    assert parsed["要点"] == ["a", "b"]


def test_parse_summary_rejects_garbage():
    assert parse_summary("模型罢工了") is None
    assert parse_summary("") is None
    assert parse_summary("{}") is None


def test_parse_summary_normalizes_string_lists():
    parsed = parse_summary('{"要点": "第一条；第二条"}')
    assert parsed["要点"] == ["第一条", "第二条"]


def test_summary_service_retries_once():
    answers = iter(["不是 JSON", '{"一句话总结":"重试成功"}'])
    calls = []

    def complete(messages, temperature):
        calls.append(temperature)
        return next(answers)

    service = SummaryService(complete)
    result = service.summarize(_transcript(text="一" * 300))
    assert result["一句话总结"] == "重试成功"
    assert len(calls) == 2


def test_summary_service_gives_up_gracefully():
    service = SummaryService(lambda messages, temperature: "还是不 JSON")
    assert service.summarize(_transcript(text="一" * 50)) is None


# ---------------------------------------------------------------- 独立音频
class _FakeEngine:
    name = "fake"
    model_size = "small"
    compute = "int8"

    def transcribe(self, path, **_kw):
        return EngineResult(text="本地音频内容", segments=[Segment(0, 5, "本地音频内容")],
                            language="zh", duration_s=5.0, elapsed_s=0.1)


def test_direct_transcriber_file(tmp_path):
    audio = tmp_path / "a.mp3"
    audio.write_bytes(b"x" * 200_000)
    store = TranscriptStore(tmp_path / "t")
    transcriber = DirectTranscriber(_FakeEngine(), store=store, work_dir=tmp_path / "w",
                                    out_dir=tmp_path / "out")
    items = transcriber.run([str(audio)], kind="file")
    assert len(items) == 1 and items[0].ok
    assert items[0].chars == 6
    # 第二次命中缓存
    again = transcriber.run([str(audio)], kind="file")
    assert again[0].ok and again[0].transcript is not None
    assert store.load(again[0].key) is not None


def test_direct_transcriber_missing_file(tmp_path):
    transcriber = DirectTranscriber(_FakeEngine(), store=TranscriptStore(tmp_path / "t"),
                                    work_dir=tmp_path / "w", out_dir=tmp_path / "out")
    items = transcriber.run([str(tmp_path / "nope.mp3")], kind="file")
    assert items[0].ok is False
    assert "文件不存在" in items[0].error


# ---------------------------------------------------------------- 导出
def test_export_writes_csv_and_txt(tmp_path):
    store = TranscriptStore(tmp_path / "t")
    item = _transcript(text="正文内容")
    item.summary = {"一句话总结": "总结", "要点": ["要点一"]}
    store.save(item)
    root, count = export_transcripts([item.aweme_id], store=store, out_root=tmp_path / "out")
    assert count == 1
    csv_text = (root / "转写汇总.csv").read_text(encoding="utf-8-sig")
    assert "正文内容" in csv_text  # 汇总里要带原文
    assert "要点一" in csv_text
    txt_files = list(root.glob("*.txt"))
    assert txt_files and "正文内容" in txt_files[0].read_text(encoding="utf-8")


def test_export_without_transcripts_raises(tmp_path):
    store = TranscriptStore(tmp_path / "t")
    with pytest.raises(FileNotFoundError):
        export_transcripts(["999"], store=store, out_root=tmp_path / "out")


def test_export_title_with_newline_does_not_crash(tmp_path):
    """抖音描述里常带换行，不能直接拼进文件名（Windows 会 Errno 22）。"""
    store = TranscriptStore(tmp_path / "t")
    item = _transcript(text="正文")
    item.title = "今天把做外贸从想到干的全过程拆开讲，看完别再说明天开始了。\n#外贸 #外贸新手 "
    store.save(item)

    root, count = export_transcripts(
        [item.aweme_id], store=store, out_root=tmp_path / "out"
    )
    assert count == 1
    txt = next(root.glob("*.txt"))
    assert "\n" not in txt.name and "\r" not in txt.name
    assert txt.name.endswith(".txt")
    assert "正文" in txt.read_text(encoding="utf-8")


def test_safe_filename_handles_reserved_and_trailing_dots():
    from utils.paths import safe_filename

    assert safe_filename("CON") == "_CON"
    assert safe_filename("a\nb\tc") == "a b c"
    assert safe_filename("标题 . ") == "标题"
    assert safe_filename("", fallback="未命名") == "未命名"


# ---------------------------------------------------------------- 编排（不联网）
def test_service_reuses_cache_without_browser(tmp_path, monkeypatch):
    import services.transcribe.service as service_mod

    store = TranscriptStore(tmp_path / "t")
    item = _transcript(aweme_id="7600000000000000002", text="缓存里的内容")
    store.save(item)

    def _boom(**_kw):
        raise AssertionError("全部命中缓存时不该启动浏览器")

    monkeypatch.setattr(service_mod, "launch", _boom)
    report = service_mod.TranscribeService(store=store).run(
        service_mod.TranscribeOptions(
            aweme_ids=[item.aweme_id], model="small", out_root=tmp_path / "out"
        )
    )
    assert report.cached == 1
    assert report.ok == 1
    assert report.error == ""
    assert report.items[0].chars == len("缓存里的内容")


def test_service_needs_login_for_uncached(tmp_path, monkeypatch):
    import services.transcribe.service as service_mod

    monkeypatch.setattr(
        service_mod, "snapshot_status",
        lambda: {"valid": False, "reason": "登录态已过期"},
    )
    report = service_mod.TranscribeService(store=TranscriptStore(tmp_path / "t")).run(
        service_mod.TranscribeOptions(aweme_ids=["7600000000000000003"])
    )
    assert report.error == "登录态已过期"
    assert report.items == []


def test_service_empty_ids(tmp_path):
    from services.transcribe.service import TranscribeOptions, TranscribeService

    report = TranscribeService(store=TranscriptStore(tmp_path / "t")).run(
        TranscribeOptions(aweme_ids=[])
    )
    assert "没有要转写" in report.error
