"""音频转写页：三种来源（视频链接 / 音频直链 / 本地音频）→ 原文 + 要点。

为什么单独开一页而不是塞进结果页：结果页的主体是"一次抓取的结果"，
而这一页处理的是"手上随便一段音频"。两者入口不同、产物不同，
混在一起会让结果页慢慢变成什么都能干的大杂烩。
"""

from __future__ import annotations

import os
import re
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Dict, List, Optional

from gui.theme import (
    AMBER,
    BG,
    CARD,
    CARD_ALT,
    FONT_BODY,
    FONT_H1,
    FONT_H2,
    FONT_SMALL,
    FONT_TINY,
    GREEN,
    RED,
    TEXT,
    TEXT_DIM,
    TEXT_MUTED,
)
from gui.widgets import (
    CheckBox,
    FlatButton,
    LabeledEntry,
    LogView,
    RoundedCard,
    SectionTitle,
    Segmented,
    sc,
)
from utils import config_store
from utils.logger import get_logger

log = get_logger("douyin_transcribe")

MODEL_CHOICES = [
    ("base", "base · 74MB · 最快"),
    ("small", "small · 460MB · 推荐"),
    ("medium", "medium · 1.5GB · 更准"),
]
SOURCE_CHOICES = [("mp4", "视频音轨（默认）"), ("music", "原声直链")]

_VIDEO_ID_RE = re.compile(r"(?:video/|modal_id=)(\d{15,25})|^(\d{15,25})$")


def parse_video_ids(text: str) -> List[str]:
    ids: List[str] = []
    for line in (text or "").splitlines():
        line = line.strip()
        if not line:
            continue
        match = _VIDEO_ID_RE.search(line)
        if match:
            value = match.group(1) or match.group(2)
            if value and value not in ids:
                ids.append(value)
    return ids


class TranscribePage(tk.Frame):
    def __init__(self, master, app) -> None:
        super().__init__(master, bg=BG)
        self.app = app
        self.kind = "video"
        self._files: List[str] = []
        self._rows: List[str] = []
        self._current_key = ""
        self._transcripts: Dict[str, object] = {}

        self.columnconfigure(0, minsize=sc(360))
        self.columnconfigure(1, weight=1)
        self.rowconfigure(0, weight=1)

        left = tk.Frame(self, bg=BG, width=sc(360))
        left.grid(row=0, column=0, sticky="nsew", padx=(sc(20), sc(10)), pady=sc(18))
        left.pack_propagate(False)
        left.rowconfigure(2, weight=1)

        self._build_source_card(left)
        self._build_action_card(left)
        self._build_log(left)
        self._build_result()

        self.refresh_settings()

    # ------------------------------------------------------------------ 左栏
    def _build_source_card(self, parent) -> None:
        card = RoundedCard(parent, padding=sc(16))
        card.pack(fill="x", pady=(0, sc(10)))
        body = card.body

        SectionTitle(body, "转写来源").pack(fill="x")
        self.seg_kind = Segmented(
            body,
            [("video", "视频链接"), ("url", "音频直链"), ("file", "本地音频")],
            bg=CARD,
            on_change=self._on_kind,
        )
        self.seg_kind.pack(fill="x", pady=(sc(10), sc(8)))

        self.input_hint = tk.Label(
            body, text="", bg=CARD, fg=TEXT_MUTED, font=FONT_TINY,
            anchor="w", justify="left", wraplength=sc(300),
        )
        self.input_hint.pack(fill="x", pady=(0, sc(6)))

        holder = tk.Frame(body, bg=CARD_ALT, highlightthickness=1,
                          highlightbackground=CARD_ALT)
        holder.pack(fill="x")
        self.input_text = tk.Text(
            holder, height=5, bg=CARD_ALT, fg=TEXT, font=FONT_SMALL, relief="flat",
            bd=0, highlightthickness=0, wrap="word", insertbackground=TEXT,
            padx=sc(10), pady=sc(8), undo=True,
        )
        self.input_text.pack(fill="x")
        self.input_text.bind("<FocusIn>", lambda _e: holder.configure(highlightbackground=RED))
        self.input_text.bind("<FocusOut>", lambda _e: holder.configure(highlightbackground=CARD_ALT))

        self.file_row = tk.Frame(body, bg=CARD)
        self.pick_btn = FlatButton(
            self.file_row, "选择音频文件…", self._pick_files, variant="ghost",
            width=150, height=32, font=FONT_SMALL, bg=CARD,
        )
        self.pick_btn.pack(side="left")
        self.file_label = tk.Label(
            self.file_row, text="支持 mp3 / m4a / wav / mp4", bg=CARD, fg=TEXT_MUTED,
            font=FONT_TINY,
        )
        self.file_label.pack(side="left", padx=(sc(10), 0))

        self._on_kind("video")

    def _build_action_card(self, parent) -> None:
        card = RoundedCard(parent, padding=sc(16))
        card.pack(fill="x", pady=(0, sc(10)))
        body = card.body

        SectionTitle(body, "转写设置").pack(fill="x", pady=(0, sc(8)))

        row = tk.Frame(body, bg=CARD)
        row.pack(fill="x", pady=(0, sc(8)))
        tk.Label(row, text="模型", bg=CARD, fg=TEXT_DIM, font=FONT_SMALL, width=6,
                 anchor="w").pack(side="left")
        self.model_var = tk.StringVar()
        self.model_box = ttk.Combobox(
            row, textvariable=self.model_var, state="readonly",
            values=[label for _key, label in MODEL_CHOICES], font=FONT_SMALL,
            style="Dark.TCombobox",
        )
        self.model_box.pack(side="left", fill="x", expand=True)
        self.btn_fetch = FlatButton(
            row, "下载模型", self._on_fetch_model, variant="ghost", width=96, height=30,
            font=FONT_SMALL, bg=CARD,
        )
        self.btn_fetch.pack(side="left", padx=(sc(8), 0))

        row2 = tk.Frame(body, bg=CARD)
        row2.pack(fill="x", pady=(0, sc(10)))
        tk.Label(row2, text="音源", bg=CARD, fg=TEXT_DIM, font=FONT_SMALL, width=6,
                 anchor="w").pack(side="left")
        self.source_var = tk.StringVar()
        self.source_box = ttk.Combobox(
            row2, textvariable=self.source_var, state="readonly",
            values=[label for _key, label in SOURCE_CHOICES], font=FONT_SMALL,
            style="Dark.TCombobox",
        )
        self.source_box.pack(side="left", fill="x", expand=True)

        self.var_summary = tk.BooleanVar(value=True)
        self.var_keep = tk.BooleanVar(value=False)
        CheckBox(body, "自动生成要点（需要配置模型）", self.var_summary, bg=CARD).pack(
            fill="x", pady=(0, sc(2))
        )
        CheckBox(body, "保留音频文件（默认不保留，转完即删）", self.var_keep, bg=CARD).pack(
            fill="x", pady=(0, sc(8))
        )

        actions = tk.Frame(body, bg=CARD)
        actions.pack(fill="x", pady=(sc(4), 0))
        self.btn_start = FlatButton(
            actions, "开始转写", self._on_start, variant="primary", width=132, height=40,
            bg=CARD,
        )
        self.btn_start.pack(side="left")
        self.btn_stop = FlatButton(
            actions, "停止", self._on_stop, variant="ghost", width=76, height=40, bg=CARD,
        )
        self.btn_stop.pack(side="left", padx=(sc(8), 0))

        self.progress = ttk.Progressbar(body, mode="determinate", maximum=100)
        self.progress.pack(fill="x", pady=(sc(10), sc(4)))
        self.status_label = tk.Label(
            body, text="空闲", bg=CARD, fg=TEXT_MUTED, font=FONT_TINY, anchor="w",
        )
        self.status_label.pack(fill="x")

    def _build_log(self, parent) -> None:
        card = RoundedCard(parent, padding=sc(12))
        card.pack(fill="both", expand=True)
        SectionTitle(card.body, "运行日志", bg=CARD).pack(fill="x", pady=(0, sc(6)))
        self.log_view = LogView(card.body, bg=CARD, height=8)
        self.log_view.pack(fill="both", expand=True)

    # ------------------------------------------------------------------ 右栏
    def _build_result(self) -> None:
        card = RoundedCard(self, padding=sc(14))
        card.grid(row=0, column=1, sticky="nsew", padx=(sc(10), sc(20)), pady=sc(18))
        body = card.body
        body.rowconfigure(1, weight=1)
        body.rowconfigure(3, weight=2)
        body.columnconfigure(0, weight=1)

        head = tk.Frame(body, bg=CARD)
        head.grid(row=0, column=0, sticky="ew", pady=(0, sc(8)))
        tk.Label(head, text="转写结果", bg=CARD, fg=TEXT, font=FONT_H2).pack(side="left")
        self.count_label = tk.Label(
            head, text="0 条", bg=CARD, fg=TEXT_MUTED, font=FONT_TINY,
        )
        self.count_label.pack(side="left", padx=(sc(8), 0))
        FlatButton(
            head, "导出", self._on_export, variant="ghost", width=72, height=28,
            font=FONT_TINY, bg=CARD,
        ).pack(side="right")
        FlatButton(
            head, "打开目录", self._open_dir, variant="ghost", width=88, height=28,
            font=FONT_TINY, bg=CARD,
        ).pack(side="right", padx=(0, sc(6)))

        tree_wrap = tk.Frame(body, bg=CARD)
        tree_wrap.grid(row=1, column=0, sticky="nsew")
        tree_wrap.rowconfigure(0, weight=1)
        tree_wrap.columnconfigure(0, weight=1)

        columns = ("name", "dur", "chars", "status")
        self.tree = ttk.Treeview(
            tree_wrap, columns=columns, show="headings", height=7, style="Dark.Treeview",
        )
        for field, title, width, anchor in (
            ("name", "名称", 300, "w"),
            ("dur", "时长", 70, "e"),
            ("chars", "字数", 70, "e"),
            ("status", "状态", 150, "w"),
        ):
            self.tree.heading(field, text=title, anchor=anchor)
            self.tree.column(field, width=sc(width), minwidth=sc(min(width, 70)),
                             anchor=anchor, stretch=(field == "name"))
        self.tree.grid(row=0, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(
            tree_wrap, orient="vertical", command=self.tree.yview,
            style="Dark.Vertical.TScrollbar",
        )
        scroll.grid(row=0, column=1, sticky="ns")
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.bind("<<TreeviewSelect>>", self._on_select_row)

        head2 = tk.Frame(body, bg=CARD)
        head2.grid(row=2, column=0, sticky="ew", pady=(sc(10), sc(4)))
        tk.Label(head2, text="内容", bg=CARD, fg=TEXT, font=FONT_H2).pack(side="left")
        self.seg_view = Segmented(
            head2, [("text", "原文"), ("points", "要点")], bg=CARD, on_change=self._render_view
        )
        self.seg_view.pack(side="left", padx=(sc(12), 0))
        FlatButton(
            head2, "复制", self._copy_view, variant="ghost", width=64, height=28,
            font=FONT_TINY, bg=CARD,
        ).pack(side="right")

        text_wrap = tk.Frame(body, bg=CARD_ALT)
        text_wrap.grid(row=3, column=0, sticky="nsew")
        text_wrap.rowconfigure(0, weight=1)
        text_wrap.columnconfigure(0, weight=1)
        self.body_text = tk.Text(
            text_wrap, bg=CARD_ALT, fg=TEXT_DIM, font=FONT_SMALL, relief="flat", bd=0,
            highlightthickness=0, wrap="word", padx=sc(10), pady=sc(8),
        )
        self.body_text.grid(row=0, column=0, sticky="nsew")
        scroll2 = ttk.Scrollbar(
            text_wrap, orient="vertical", command=self.body_text.yview,
            style="Dark.Vertical.TScrollbar",
        )
        scroll2.grid(row=0, column=1, sticky="ns")
        self.body_text.configure(yscrollcommand=scroll2.set, state="disabled")

    # ------------------------------------------------------------------ 设置
    def refresh_settings(self) -> None:
        conf = config_store.load()
        model = str(conf.get("whisper_model") or "small")
        self.model_var.set(next((label for key, label in MODEL_CHOICES if key == model),
                                MODEL_CHOICES[1][1]))
        source = str(conf.get("audio_source") or "mp4")
        self.source_var.set(next((label for key, label in SOURCE_CHOICES if key == source),
                                 SOURCE_CHOICES[0][1]))
        self.var_summary.set(bool(conf.get("transcribe_autosummary", True)))
        self.var_keep.set(bool(conf.get("keep_audio", False)))

    def model_key(self) -> str:
        label = self.model_var.get()
        for key, text in MODEL_CHOICES:
            if text == label:
                return key
        return "small"

    def source_key(self) -> str:
        label = self.source_var.get()
        for key, text in SOURCE_CHOICES:
            if text == label:
                return key
        return "mp4"

    # ------------------------------------------------------------------ 交互
    def _on_kind(self, kind: str) -> None:
        self.kind = kind
        if kind == "file":
            self.file_row.pack(fill="x", pady=(sc(8), 0))
            self.input_hint.configure(
                text="选本地音频文件（可多选）。不经过抖音，直接转写。"
            )
        else:
            self.file_row.pack_forget()
            if kind == "url":
                self.input_hint.configure(
                    text="每行一条音频直链（mp3 / m4a / wav / mp4 的 http 地址）。"
                )
            else:
                self.input_hint.configure(
                    text="每行一条作品链接或作品 ID（支持 https://www.douyin.com/video/xxx）。"
                )

    def _pick_files(self) -> None:
        paths = filedialog.askopenfilenames(
            title="选择音频文件",
            filetypes=[("音频/视频", "*.mp3 *.m4a *.wav *.mp4 *.flac *.aac *.ogg"),
                       ("全部文件", "*.*")],
        )
        if not paths:
            return
        self._files = list(paths)
        self.file_label.configure(text=f"已选 {len(self._files)} 个文件")

    def _on_start(self) -> None:
        text = self.input_text.get("1.0", "end").strip()
        model = self.model_key()
        if not self._ensure_model_ready(model):
            return
        autosummary = bool(self.var_summary.get())
        keep_audio = bool(self.var_keep.get())
        if self.kind == "file":
            paths = self._files or [line.strip() for line in text.splitlines() if line.strip()]
            if not paths:
                messagebox.showinfo("还没有文件", "先选几个音频文件。")
                return
            self.app.start_transcribe_direct("file", paths, model=model,
                                             autosummary=autosummary,
                                             keep_audio=keep_audio)
            return
        if self.kind == "url":
            urls = [line.strip() for line in text.splitlines()
                    if line.strip().startswith("http")]
            if not urls:
                messagebox.showinfo("还没有链接", "每行粘一条音频直链。")
                return
            self.app.start_transcribe_direct("url", urls, model=model,
                                             autosummary=autosummary,
                                             keep_audio=keep_audio)
            return
        ids = parse_video_ids(text or self.app.current_video_ids_text())
        if not ids:
            messagebox.showinfo("还没有作品", "粘作品链接/ID，或在结果页勾选后点「转写选中」。")
            return
        self.app.start_transcribe(ids, model=model, source=self.source_key(),
                                  autosummary=autosummary, keep_audio=keep_audio)

    def _model_dir(self) -> Path:
        from services.transcribe.service import MODEL_DIR

        return MODEL_DIR

    def _ensure_model_ready(self, model: str) -> bool:
        """模型没缓存就先问要不要下，别让用户等 20 秒再看到英文堆栈。"""
        from services.transcribe.engine import MODEL_SIZE_MB, is_model_cached

        if is_model_cached(model, self._model_dir()):
            return True
        size_mb = MODEL_SIZE_MB.get(model, 0)
        if not messagebox.askyesno(
            "模型还没下载",
            f"本机还没有 whisper「{model}」模型，首次使用要下载约 {size_mb} MB。\n"
            f"现在下载吗？（已默认走 hf-mirror 镜像，通常 1~3 分钟）",
        ):
            return False
        self._on_fetch_model()
        return False

    def _on_fetch_model(self) -> None:
        if getattr(self, "_fetching", False):
            return
        self._fetching = True
        self.btn_fetch.set_enabled(False)
        model = self.model_key()
        self.append_log(f"开始下载模型 {model}（镜像 hf-mirror）…", "step")

        def worker() -> None:
            from services.transcribe.engine import ensure_model

            try:
                path = ensure_model(model, self._model_dir(),
                                    on_event=lambda text: self.after(
                                        0, self.append_log, text))
                self.after(0, self.append_log, f"✅ 模型就绪：{path}", "ok")
            except Exception as exc:  # noqa: BLE001
                self.after(0, self.append_log,
                           f"⛔ 模型下载失败：{type(exc).__name__}: {exc}", "err")
            finally:
                self.after(0, self._fetch_finished)

        thread = threading.Thread(target=worker, daemon=True)
        thread.start()

    def _fetch_finished(self) -> None:
        self._fetching = False
        self.btn_fetch.set_enabled(True)

    def _on_stop(self) -> None:
        self.app.stop_transcribe()

    # ------------------------------------------------------------------ 事件
    def set_busy(self, busy: bool, text: str = "") -> None:
        self.status_label.configure(
            text=text or ("转写中…" if busy else "空闲"),
            fg=AMBER if busy else TEXT_MUTED,
        )
        if not busy:
            self.progress.configure(value=0)

    def append_log(self, text: str, level: str = "info") -> None:
        self.log_view.append(text, level)

    def begin(self, total: int) -> None:
        self._rows.clear()
        self._transcripts.clear()
        self.tree.delete(*self.tree.get_children())
        self.progress.configure(value=0, maximum=max(total, 1))
        self.count_label.configure(text=f"0 / {total} 条")
        self.set_busy(True, f"转写中… 0 / {total}")
        self._total = total

    def on_item(self, payload: dict) -> None:
        aweme_id = str(payload.get("aweme_id") or "")
        if not aweme_id:
            return
        transcript = payload.get("transcript")
        if transcript is not None:
            self._transcripts[aweme_id] = transcript
        name = str(payload.get("title") or aweme_id)[:46]
        duration = ""
        loaded = transcript or self.app.load_transcript(aweme_id)
        if loaded is not None:
            self._transcripts[aweme_id] = loaded
            duration = f"{loaded.duration_s:.0f}s"
        chars = f"{int(payload.get('chars') or 0):,}"
        if payload.get("cached"):
            status = "♻️ 复用缓存"
        elif payload.get("ok"):
            status = "✅ 完成"
        else:
            status = f"❌ {str(payload.get('error') or '')[:40]}"
        if aweme_id in self._rows:
            index = self._rows.index(aweme_id)
            iid = f"row{index}"
            self.tree.item(iid, values=(name, duration, chars, status))
        else:
            self._rows.append(aweme_id)
            iid = f"row{len(self._rows) - 1}"
            self.tree.insert("", "end", iid=iid, values=(name, duration, chars, status))
        self.progress.configure(value=len(self._rows))
        self.count_label.configure(
            text=f"{len(self._rows)} / {getattr(self, '_total', len(self._rows))} 条"
        )
        if self._current_key in ("", aweme_id):
            self._current_key = aweme_id
            if self.seg_view.get() != "text":
                self.seg_view.set("text")
            self._render_view(self.seg_view.get() or "text")

    def on_done(self, payload: dict) -> None:
        ok = payload.get("ok", 0)
        cached = payload.get("cached", 0)
        failed = payload.get("failed", 0)
        elapsed = payload.get("elapsed", 0)
        error = payload.get("error") or ""
        summary = f"完成：成功 {ok} · 复用 {cached} · 失败 {failed} · {elapsed:.1f} 秒"
        self.status_label.configure(text=("⛔ " if error else "") + (error or summary),
                                    fg=RED if error else GREEN)
        self.progress.configure(value=self.progress.cget("maximum"))
        self.set_busy(False)

    # ------------------------------------------------------------------ 展示
    def _on_select_row(self, _event=None) -> None:
        selection = self.tree.selection()
        if not selection:
            return
        iid = selection[0]
        index = int(iid.replace("row", "")) if iid.startswith("row") else -1
        if index < 0 or index >= len(self._rows):
            return
        self._current_key = self._rows[index]
        self._render_view(self.seg_view.get() or "text")

    def _current_transcript(self):
        """先看内存，再从 data/transcripts 读 —— 事件里不带全文，避免队列里塞大对象。"""
        transcript = self._transcripts.get(self._current_key)
        if transcript is None and self._current_key:
            try:
                transcript = self.app.load_transcript(self._current_key)
            except Exception:  # noqa: BLE001
                transcript = None
            if transcript is not None:
                self._transcripts[self._current_key] = transcript
        return transcript

    def _render_view(self, mode: str) -> None:
        transcript = self._current_transcript()
        self.body_text.configure(state="normal")
        self.body_text.delete("1.0", "end")
        if transcript is None:
            self.body_text.insert("1.0", "选一条转写结果查看内容。")
        elif mode == "points":
            summary = getattr(transcript, "summary", None) or {}
            if not summary:
                self.body_text.insert("1.0", "这条还没有要点：点结果页的「生成要点」或在设置里开自动要点。")
            else:
                lines = [f"一句话总结：{summary.get('一句话总结', '')}"]
                if summary.get("主题"):
                    lines.append(f"主题：{summary['主题']}")
                for label in ("要点", "涉及数据", "提到的工具", "可执行建议", "金句"):
                    values = summary.get(label) or []
                    if values:
                        lines.append(f"\n【{label}】")
                        lines.extend(f"· {value}" for value in values)
                self.body_text.insert("1.0", "\n".join(lines))
        else:
            warnings = getattr(transcript, "warnings", []) or []
            head = f"{transcript.title}\n{transcript.chars:,} 字 · {transcript.duration_s:.0f} 秒"
            if warnings:
                head += "\n⚠️ " + "；".join(warnings)
            self.body_text.insert("1.0", head + "\n" + "=" * 50 + "\n" + transcript.text)
        self.body_text.configure(state="disabled")

    def _copy_view(self) -> None:
        content = self.body_text.get("1.0", "end").strip()
        if content:
            self.clipboard_clear()
            self.clipboard_append(content)
            self.status_label.configure(text="已复制到剪贴板", fg=TEXT_MUTED)

    def _on_export(self) -> None:
        if not self._rows:
            messagebox.showinfo("没有结果", "先转写几条。")
            return
        self.app.export_transcripts(self._rows)

    def _open_dir(self) -> None:
        """打开转写内容的目录（不是临时的 audio 目录）。"""
        from services.transcribe.export import standalone_dir
        from utils.paths import ensure_dir

        target = getattr(self.app, "transcribe_output_dir", None) or standalone_dir()
        target = ensure_dir(target)
        try:
            os.startfile(str(target))  # type: ignore[attr-defined]
        except Exception as exc:  # noqa: BLE001
            messagebox.showwarning("打不开", str(exc))
