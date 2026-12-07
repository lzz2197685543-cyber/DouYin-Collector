"""问答页：对着转写内容提问，带引用跳转。

为什么供应商配置放在这一页而不是"设置"：它是聊天的前置条件，
不是全局偏好。用户在聊天页发现"没有可用模型"，就地加一个，两分钟内能用上；
要去设置页翻三层才能加 key，体验差一个档。

所有请求在后台线程里跑，主线程只负责把 delta 拼到文本框里。
"""

from __future__ import annotations

import queue
import threading
import tkinter as tk
import webbrowser
from tkinter import messagebox, ttk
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
    FlatButton,
    LabeledEntry,
    RoundedCard,
    SectionTitle,
    Segmented,
    sc,
)
from gui import markdown, theme
from services.chat.llm import LLMError
from services.chat.models import ChatMessage, Citation, Provider
from services.chat.service import ChatError, ChatService

SCOPE_OPTIONS = [("pick", "选视频…"), ("free", "自由聊天")]


class ChatPage(tk.Frame):
    def __init__(self, master, app) -> None:
        super().__init__(master, bg=BG)
        self.app = app
        self.service = ChatService()
        self.scope = "pick"
        self._single_id = ""
        self._picked_ids: List[str] = []
        self._providers: List[Provider] = []
        self._citations: List[Citation] = []
        self._history: List[ChatMessage] = []
        self._conv_id = 0
        self._queue: "queue.Queue[tuple]" = queue.Queue()
        self._running = False
        self._stop_flag = threading.Event()
        self._reply_buffer: List[str] = []
        self._answer_start = "end-1c"
        self._last_markdown = ""

        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)

        self._build_top()
        self._build_body()
        self._build_input()
        self.refresh_theme()

        self.refresh_providers()
        self._update_scope_label()
        self._poll()

    # ------------------------------------------------------------------ 顶部
    def _build_top(self) -> None:
        card = RoundedCard(self, padding=sc(14))
        card.grid(row=0, column=0, sticky="ew", padx=sc(20), pady=(sc(14), sc(8)))
        body = card.body

        row = tk.Frame(body, bg=CARD)
        row.pack(fill="x")
        tk.Label(row, text="供应商", bg=CARD, fg=TEXT_DIM, font=FONT_SMALL).pack(side="left")
        self.provider_var = tk.StringVar()
        self.provider_box = ttk.Combobox(
            row, textvariable=self.provider_var, state="readonly", width=18,
            font=FONT_SMALL, style="Dark.TCombobox",
        )
        self.provider_box.pack(side="left", padx=(sc(6), sc(6)))
        self.provider_box.bind("<<ComboboxSelected>>", self._on_provider_picked)

        FlatButton(
            row, "管理…", self._open_provider_dialog, variant="ghost", width=72, height=30,
            font=FONT_TINY, bg=CARD,
        ).pack(side="left")
        FlatButton(
            row, "提示词…", self._open_prompt_dialog, variant="ghost", width=82, height=30,
            font=FONT_TINY, bg=CARD,
        ).pack(side="left", padx=(sc(6), 0))

        tk.Label(row, text="模型", bg=CARD, fg=TEXT_DIM, font=FONT_SMALL).pack(
            side="left", padx=(sc(14), 0)
        )
        self.model_var = tk.StringVar()
        self.model_box = ttk.Combobox(
            row, textvariable=self.model_var, state="readonly", width=30,
            font=FONT_SMALL, style="Dark.TCombobox",
        )
        self.model_box.pack(side="left", padx=(sc(6), sc(6)))
        self.model_box.bind("<<ComboboxSelected>>", lambda _e: self._remember_choice())
        FlatButton(
            row, "↻ 拉取模型", self._sync_models, variant="ghost", width=100, height=30,
            font=FONT_TINY, bg=CARD,
        ).pack(side="left")

        row2 = tk.Frame(body, bg=CARD)
        row2.pack(fill="x", pady=(sc(10), 0))
        self.seg_scope = Segmented(
            row2, SCOPE_OPTIONS, bg=CARD, on_change=self._on_scope_change
        )
        self.seg_scope.pack(side="left")
        self.scope_label = tk.Label(
            row2, text="", bg=CARD, fg=TEXT_MUTED, font=FONT_TINY
        )
        self.scope_label.pack(side="left", padx=(sc(12), 0))
        self.btn_pick = FlatButton(
            row2, "改选…", self._open_picker, variant="ghost", width=70, height=28,
            font=FONT_TINY, bg=CARD,
        )
        FlatButton(
            row2, "新会话", self._new_conversation, variant="ghost", width=80, height=28,
            font=FONT_TINY, bg=CARD,
        ).pack(side="right")

    # ------------------------------------------------------------------ 主体
    def _build_body(self) -> None:
        wrap = tk.Frame(self, bg=BG)
        wrap.grid(row=1, column=0, sticky="nsew", padx=sc(20), pady=(0, sc(8)))
        wrap.columnconfigure(0, weight=1)
        wrap.rowconfigure(0, weight=1)

        card = RoundedCard(wrap, padding=sc(12))
        card.grid(row=0, column=0, sticky="nsew")
        self.chat_text = tk.Text(
            card.body, bg=CARD, fg=TEXT_DIM, font=FONT_BODY, relief="flat", bd=0,
            highlightthickness=0, wrap="word", padx=sc(8), pady=sc(6), spacing1=2,
            spacing3=6, state="disabled",
        )
        self.chat_text.pack(side="left", fill="both", expand=True)
        scroll = ttk.Scrollbar(
            card.body, orient="vertical", command=self.chat_text.yview,
            style="Dark.Vertical.TScrollbar",
        )
        scroll.pack(side="right", fill="y")
        self.chat_text.configure(yscrollcommand=scroll.set)
        markdown.configure_tags(self.chat_text, self._palette())

        side_holder = tk.Frame(wrap, bg=BG, width=sc(250))
        side_holder.grid(row=0, column=1, sticky="ns", padx=(sc(8), 0))
        side_holder.pack_propagate(False)
        side = RoundedCard(side_holder, padding=sc(10))
        side.pack(fill="both", expand=True)
        tk.Label(side.body, text="引用", bg=CARD, fg=TEXT, font=FONT_H2, anchor="w").pack(
            fill="x", pady=(0, sc(6))
        )
        self.cite_list = tk.Listbox(
            side.body, bg=CARD_ALT, fg=TEXT_DIM, font=FONT_TINY, relief="flat", bd=0,
            highlightthickness=0, selectbackground=RED, activestyle="none",
        )
        self.cite_list.pack(fill="both", expand=True)
        self.cite_list.bind("<Double-1>", self._open_citation)
        tk.Label(
            side.body, text="双击引用打开对应视频", bg=CARD, fg=TEXT_MUTED,
            font=FONT_TINY, anchor="w",
        ).pack(fill="x", pady=(sc(6), 0))

        self.write_welcome()

    # ------------------------------------------------------------------ 输入
    def _build_input(self) -> None:
        bottom = tk.Frame(self, bg=BG)
        bottom.grid(row=2, column=0, sticky="ew", padx=sc(20), pady=(0, sc(16)))
        bottom.columnconfigure(0, weight=1)

        self._input_holder = holder = tk.Frame(
            bottom, bg=CARD_ALT, highlightthickness=1, highlightbackground=CARD_ALT)
        holder.grid(row=0, column=0, sticky="ew")
        self.question = tk.Text(
            holder, height=3, bg=CARD_ALT, fg=TEXT, font=FONT_BODY, relief="flat", bd=0,
            highlightthickness=0, wrap="word", insertbackground=TEXT, padx=sc(10), pady=sc(8),
        )
        self.question.pack(fill="x")
        self.question.bind("<FocusIn>", lambda _e: holder.configure(highlightbackground=RED))
        self.question.bind("<FocusOut>", lambda _e: holder.configure(highlightbackground=CARD_ALT))
        self.question.bind("<Control-Return>", self._on_send_key)

        self.btn_send = FlatButton(
            bottom, "发送", self._on_send, variant="primary", width=96, height=40, bg=BG,
        )
        self.btn_send.grid(row=0, column=1, padx=(sc(8), 0), sticky="n")
        self.btn_stop = FlatButton(
            bottom, "停止", self._on_stop, variant="ghost", width=76, height=40, bg=BG,
        )
        self.btn_stop.grid(row=0, column=2, padx=(sc(6), 0), sticky="n")
        self.btn_copy = FlatButton(
            bottom, "复制 Markdown", self._copy_answer, variant="ghost", width=130, height=40,
            bg=BG, font=FONT_SMALL,
        )
        self.btn_copy.grid(row=0, column=3, padx=(sc(6), 0), sticky="n")
        self.btn_copy.set_enabled(False)
        tk.Label(
            bottom, text="Ctrl+Enter 发送 · 复制的是模型原始 Markdown", bg=BG, fg=TEXT_MUTED,
            font=FONT_TINY,
        ).grid(row=1, column=0, columnspan=4, sticky="w", pady=(sc(4), 0))

    # ------------------------------------------------------------------ 供应商
    def refresh_providers(self) -> None:
        try:
            self._providers = self.service.providers()
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("读配置失败", str(exc))
            return
        labels = [p.name for p in self._providers]
        self.provider_box.configure(values=labels)
        if labels and self.provider_var.get() not in labels:
            self.provider_var.set(labels[0])
        self._on_provider_change()
        if not labels:
            self.write_welcome(
                "还没有模型供应商。点上面的「管理…」→ 新建，填名称、Base URL、API Key，\n"
                "再点「测试连接」「拉取模型」，就能在这里选模型提问了。\n\n"
            )

    def _current_provider(self) -> Optional[Provider]:
        name = self.provider_var.get()
        for provider in self._providers:
            if provider.name == name:
                return provider
        return None

    def _on_provider_change(self) -> None:
        provider = self._current_provider()
        models = self.service.models(provider.id) if provider else []
        labels = [m.model_id for m in models]
        self.model_box.configure(values=labels)
        if labels and self.model_var.get() not in labels:
            self.model_var.set(labels[0])
        if not provider:
            self.model_var.set("")

    def _on_provider_picked(self, _event=None) -> None:
        self._on_provider_change()
        self._remember_choice()

    def _remember_choice(self, provider=None, model: str = "") -> None:
        """把当前供应商/模型写回设置：转写页「生成要点」直接用这一对。"""
        provider = provider or self._current_provider()
        model = (model or self.model_var.get()).strip()
        if not provider or not model:
            return
        try:
            from utils import config_store

            conf = config_store.load()
            conf.update({"chat_provider_id": provider.id, "chat_model": model})
            config_store.save(conf)
        except Exception:  # noqa: BLE001
            return
        self.app.settings["chat_provider_id"] = provider.id
        self.app.settings["chat_model"] = model

    def _sync_models(self) -> None:
        provider = self._current_provider()
        if not provider:
            messagebox.showinfo("没有供应商", "先点「管理…」加一个。")
            return
        try:
            count = self.service.sync_models(provider.id)
        except (ChatError, LLMError) as exc:
            messagebox.showerror("拉取失败", str(exc))
            return
        self.refresh_providers()
        messagebox.showinfo("拉取完成", f"拿到 {count} 个模型，已填进下拉框。")

    def _open_provider_dialog(self) -> None:
        ProviderDialog(self, self)

    # ------------------------------------------------------------------ 范围
    def _on_scope_change(self, scope: str) -> None:
        if scope == "pick":
            if not self._picked_ids:
                # 第一次切过来：直接把选视频弹窗摊开，不让用户面对一个空范围
                self._open_picker()
            self.btn_pick.pack(side="left", padx=(sc(8), 0))
        else:
            self.btn_pick.pack_forget()
        self.scope = scope
        self._update_scope_label()

    def _open_picker(self):
        from gui.pages.chat_extras import choose_videos

        picked = choose_videos(self, self._picked_ids, store=self.app.transcript_store)
        if picked is None:
            return None
        self._picked_ids = list(picked)
        self.scope = "pick"
        self.seg_scope.set("pick")
        self.btn_pick.pack(side="left", padx=(sc(8), 0))
        self._update_scope_label()
        return picked

    def _open_prompt_dialog(self) -> None:
        from gui.pages.chat_extras import edit_prompts

        edit_prompts(self, self)

    def set_single(self, video_id: str, title: str = "") -> None:
        """从结果页「去问答」过来：就问这一条。"""
        if video_id:
            self.set_picked([video_id])

    def set_picked(self, video_ids) -> None:
        """结果页单条/多条「去问答」：直接进「选视频」范围。"""
        self._picked_ids = [str(item) for item in (video_ids or []) if str(item).strip()]
        self.scope = "pick"
        self.seg_scope.set("pick")
        self.btn_pick.pack(side="left", padx=(sc(8), 0))
        self._update_scope_label()

    def _update_scope_label(self) -> None:
        try:
            if self.scope == "pick":
                transcripts = self.app.collect_transcripts("pick", self._picked_ids)
            else:
                transcripts = self.app.collect_transcripts(
                    self.scope, [self._single_id] if self._single_id else []
                )
        except Exception:  # noqa: BLE001
            transcripts = []
        count = len(transcripts)
        if self.scope == "free":
            text = "不检索转写，直接和模型聊（凭它自己的知识回答）"
        else:
            chars = sum(t.chars for t in transcripts)
            if count:
                text = f"已选 {count} 条 · {chars:,} 字（点「改选…」调整）"
            else:
                text = "还没选视频：点「选视频…」勾几条"
        self.scope_label.configure(text=text)

    # ------------------------------------------------------------------ 会话
    def _new_conversation(self) -> None:
        self._history.clear()
        self._conv_id = 0
        self._citations = []
        self.cite_list.delete(0, "end")
        self._last_markdown = ""
        self.btn_copy.set_enabled(False)
        self.write_welcome()
        self._update_scope_label()

    def write_welcome(self, prefix: str = "") -> None:
        self.chat_text.configure(state="normal")
        self.chat_text.delete("1.0", "end")
        if prefix:
            self.chat_text.insert("end", prefix, "meta")
        self.chat_text.insert(
            "end",
            "对着转写内容提问，比如：\n"
            "· 他提到的工具有哪些？各自解决了什么问题？\n"
            "· 这几条视频的核心结论是什么？用了哪些数据支撑？\n"
            "· 哪几条视频讲了同一个套路？\n\n",
            "meta",
        )
        self.chat_text.configure(state="disabled")

    # ------------------------------------------------------------------ 发送
    def _on_send_key(self, _event=None):
        self._on_send()
        return "break"

    def _on_send(self) -> None:
        if self._running:
            return
        question = self.question.get("1.0", "end").strip()
        if not question:
            return
        provider = self._current_provider()
        if provider is None:
            messagebox.showinfo("没有供应商", "先点「管理…」加一个，填 Base URL 和 Key。")
            return
        model = self.model_var.get().strip()
        if not model:
            messagebox.showinfo("没有模型", "点「↻ 拉取模型」，或管理里手填模型名。")
            return

        if self.scope == "free":
            transcripts = []
        else:
            transcripts = self.app.collect_transcripts("pick", self._picked_ids)
            if not transcripts:
                messagebox.showinfo(
                    "没有可问的内容",
                    "当前范围里还没有转写结果。先在结果页勾选几条点「转写选中」，"
                    "或者切到「自由聊天」直接问。",
                )
                return

        # 记住这次选的供应商/模型：转写页「生成要点」也用它
        self._remember_choice(provider, model)

        self.question.delete("1.0", "end")
        if not self._history:
            # 第一次提问：把欢迎提示清掉，别和对话混在一起
            self.chat_text.configure(state="normal")
            self.chat_text.delete("1.0", "end")
            self.chat_text.configure(state="disabled")
        self._append_block("你", question, "user")
        self._append_block("助手", "", "assistant")
        self._answer_start = self.chat_text.index("end-1c")
        self._last_markdown = ""
        self.btn_copy.set_enabled(False)
        self._reply_buffer = []
        self._citations = []
        self.cite_list.delete(0, "end")
        self._running = True
        self._stop_flag.clear()
        self.btn_send.set_enabled(False)
        if self.scope == "free":
            self.scope_label.configure(text="自由聊天中（不检索转写）")
        else:
            self._update_scope_label()

        history = list(self._history)
        self._history.append(ChatMessage(role="user", content=question))
        single = self._single_id

        def worker() -> None:
            try:
                reply = self.service.answer(
                    question=question,
                    scope=self.scope,
                    context_key=single,
                    provider_id=provider.id,
                    model=model,
                    history=history,
                    transcripts=transcripts,
                    on_delta=lambda piece: self._queue.put(("delta", piece)),
                    should_stop=self._stop_flag.is_set,
                )
                self._queue.put(("done", reply))
            except ChatError as exc:
                self._queue.put(("error", str(exc)))
            except Exception as exc:  # noqa: BLE001
                self._queue.put(("error", f"{type(exc).__name__}: {exc}"))

        threading.Thread(target=worker, daemon=True).start()

    def _on_stop(self) -> None:
        self._stop_flag.set()

    # ------------------------------------------------------------------ 轮询
    def _poll(self) -> None:
        try:
            while True:
                kind, payload = self._queue.get_nowait()
                if kind == "delta":
                    self._reply_buffer.append(payload)
                    self.chat_text.configure(state="normal")
                    self.chat_text.insert("end", payload, "assistant")
                    self.chat_text.see("end")
                    self.chat_text.configure(state="disabled")
                elif kind == "done":
                    self._finish_reply(payload)
                elif kind == "error":
                    self._fail_reply(str(payload))
        except queue.Empty:
            pass
        self.after(60, self._poll)

    def _finish_reply(self, reply) -> None:
        content = (getattr(reply, "content", "") or "").strip()
        self._last_markdown = content
        if not content:
            content = "（模型没有返回内容）"
        # 流式期间插的是半截 Markdown，这里整段重排一次
        markdown.render_markdown(
            self.chat_text, content, clear_from=self._answer_start,
        )
        meta = f"\n· {getattr(reply, 'model', '')} · {getattr(reply, 'elapsed_s', 0):.1f} 秒"
        if getattr(reply, "stopped", False):
            meta += " · 已停止"
        self.chat_text.configure(state="normal")
        self.chat_text.insert("end", meta + "\n\n", "meta")
        self.chat_text.configure(state="disabled")
        self.chat_text.see("end")
        self.btn_copy.set_enabled(bool(self._last_markdown))

        self._citations = list(getattr(reply, "citations", []) or [])
        self.cite_list.delete(0, "end")
        for citation in self._citations:
            self.cite_list.insert("end", citation.line())

        self._history.append(ChatMessage(
            role="assistant", content=content, citations=self._citations,
            llm_model=getattr(reply, "model", ""),
        ))
        self._save_conversation(content, reply)
        self._running = False
        self.btn_send.set_enabled(True)

    def _copy_answer(self) -> None:
        if not self._last_markdown:
            return
        try:
            self.clipboard_clear()
            self.clipboard_append(self._last_markdown)
            self.update_idletasks()
        except tk.TclError:
            return
        self.app.log_gui("✅ 已复制回答（Markdown）", "ok")

    def refresh_theme(self) -> None:
        """重新按当前配色设置文本区与所有 tag（启动和切主题都会走）。"""
        if not hasattr(self, "chat_text"):
            return
        palette = self._palette()
        markdown.configure_tags(self.chat_text, palette)
        if hasattr(self, "cite_list"):
            self.cite_list.configure(
                bg=theme.CARD_ALT, fg=theme.TEXT_DIM, selectbackground=theme.RED,
            )
        if hasattr(self, "question"):
            self.question.configure(
                bg=theme.CARD_ALT, fg=theme.TEXT, insertbackground=theme.TEXT,
            )
        if hasattr(self, "_input_holder"):
            self._input_holder.configure(bg=theme.CARD_ALT, highlightbackground=theme.CARD_ALT)

    @staticmethod
    def _palette() -> dict:
        mode = theme._THEME_MODE
        return {
            "card": theme.CARD,
            "card_alt": theme.CARD_ALT,
            "text": theme.TEXT,
            "muted": theme.TEXT_MUTED,
            # 深色用亮蓝，浅色用品牌红：两种底色下都能看清
            "accent": "#7FB2FF" if mode == "dark" else theme.RED,
            "amber": theme.AMBER,
            "border": theme.BORDER,
            "font_body": theme.FONT_BODY,
            "font_h1": theme.FONT_H1,
            "font_h2": theme.FONT_H2,
            "font_tiny": theme.FONT_TINY,
            "font_mono": ("Consolas", 10),
        }

    def _fail_reply(self, message: str) -> None:
        self.chat_text.configure(state="normal")
        self.chat_text.insert("end", f"\n⛔ {message}\n\n", "meta")
        self.chat_text.configure(state="disabled")
        self.chat_text.see("end")
        self._running = False
        self.btn_send.set_enabled(True)

    def _save_conversation(self, answer: str, reply) -> None:
        """把这一轮落库，下次打开还能看到（失败也不影响界面）。"""
        try:
            if not self._conv_id:
                provider = self._current_provider()
                title = (self._history[-2].content if len(self._history) >= 2 else "问答")[:40]
                conv = self.service.store.create_conversation(
                    title=title, scope=self.scope,
                    context_key=self._single_id,
                    provider_id=provider.id if provider else "",
                    model_id=getattr(reply, "model", ""),
                )
                self._conv_id = conv.id
            store = self.service.store
            if len(self._history) >= 2:
                store.add_message(self._conv_id, self._history[-2])
            store.add_message(self._conv_id, self._history[-1])
        except Exception as exc:  # noqa: BLE001
            print("保存会话失败：", exc)

    # ------------------------------------------------------------------ 引用
    def _open_citation(self, _event=None) -> None:
        selection = self.cite_list.curselection()
        if not selection:
            return
        citation = self._citations[selection[0]]
        url = f"https://www.douyin.com/video/{citation.aweme_id}"
        if citation.aweme_id.startswith("audio_"):
            messagebox.showinfo("本地音频", "这条是本地音频，没有对应的抖音链接。")
            return
        webbrowser.open(url)

    # ------------------------------------------------------------------ 渲染
    def _append_block(self, who: str, content: str, tag: str) -> None:
        self.chat_text.configure(state="normal")
        self.chat_text.insert("end", f"{who}\n", tag)
        if content:
            self.chat_text.insert("end", content + "\n\n", "assistant" if tag == "user" else tag)
        self.chat_text.configure(state="disabled")
        self.chat_text.see("end")


class ProviderDialog(tk.Toplevel):
    """供应商管理：增删改 + 测试连接 + 拉模型。

    做成模态而不是新页面：配置是一次性动作，做完就该消失，
    不该长期占一个导航位。
    """

    def __init__(self, master, page: ChatPage) -> None:
        super().__init__(master)
        self.page = page
        self.service = page.service
        self.transient(master.winfo_toplevel())
        self.title("模型供应商")
        self.configure(bg=BG)
        self.geometry(f"{sc(760)}x{sc(560)}")
        self.minsize(sc(680), sc(480))
        self.providers: List[Provider] = []
        self.current_id = ""

        self.columnconfigure(0, minsize=sc(210))
        self.columnconfigure(1, weight=1)
        self.rowconfigure(0, weight=1)

        left = tk.Frame(self, bg=BG)
        left.grid(row=0, column=0, sticky="nsew", padx=(sc(14), sc(6)), pady=sc(14))
        self.listbox = tk.Listbox(
            left, bg=CARD, fg=TEXT_DIM, font=FONT_SMALL, relief="flat", bd=0,
            highlightthickness=0, selectbackground=RED, activestyle="none",
        )
        self.listbox.pack(fill="both", expand=True)
        self.listbox.bind("<<ListboxSelect>>", self._on_select)
        btns = tk.Frame(left, bg=BG)
        btns.pack(fill="x", pady=(sc(8), 0))
        FlatButton(btns, "新建", self._on_new, variant="ghost", width=66, height=30,
                   font=FONT_TINY, bg=BG).pack(side="left")
        FlatButton(btns, "删除", self._on_delete, variant="danger", width=66, height=30,
                   font=FONT_TINY, bg=BG).pack(side="left", padx=(sc(6), 0))

        right = RoundedCard(self, padding=sc(16))
        right.grid(row=0, column=1, sticky="nsew", padx=(sc(6), sc(14)), pady=sc(14))
        body = right.body
        body.columnconfigure(0, weight=1)
        body.rowconfigure(6, weight=1)

        SectionTitle(body, "供应商配置").grid(row=0, column=0, sticky="ew", pady=(0, sc(8)))
        self.name_entry = LabeledEntry(body, "名称", placeholder="例如 DeepSeek", bg=CARD)
        self.name_entry.grid(row=1, column=0, sticky="ew", pady=(0, sc(6)))
        self.url_entry = LabeledEntry(
            body, "Base URL", placeholder="https://api.deepseek.com/v1", bg=CARD
        )
        self.url_entry.grid(row=2, column=0, sticky="ew", pady=(0, sc(6)))
        self.key_entry = LabeledEntry(
            body, "API Key（只存密文，留空=不改）", placeholder="sk-...", bg=CARD
        )
        self.key_entry.grid(row=3, column=0, sticky="ew", pady=(0, sc(6)))
        self.key_entry.entry.configure(show="•")

        row = tk.Frame(body, bg=CARD)
        row.grid(row=4, column=0, sticky="ew", pady=(sc(2), sc(8)))
        FlatButton(row, "保存", self._on_save, variant="primary", width=86, height=32,
                   font=FONT_SMALL, bg=CARD).pack(side="left")
        FlatButton(row, "测试连接", self._on_test, variant="ghost", width=96, height=32,
                   font=FONT_SMALL, bg=CARD).pack(side="left", padx=(sc(6), 0))
        FlatButton(row, "拉取模型", self._on_sync, variant="ghost", width=96, height=32,
                   font=FONT_SMALL, bg=CARD).pack(side="left", padx=(sc(6), 0))
        self.status = tk.Label(body, text="", bg=CARD, fg=TEXT_MUTED, font=FONT_TINY,
                              anchor="w", justify="left")
        self.status.grid(row=5, column=0, sticky="ew", pady=(0, sc(6)))

        SectionTitle(body, "模型（取消勾选 = 不在下拉框显示）").grid(
            row=6, column=0, sticky="new"
        )
        tree_wrap = tk.Frame(body, bg=CARD)
        tree_wrap.grid(row=7, column=0, sticky="nsew", pady=(sc(6), 0))
        body.rowconfigure(7, weight=1)
        tree_wrap.columnconfigure(0, weight=1)
        tree_wrap.rowconfigure(0, weight=1)
        self.tree = ttk.Treeview(
            tree_wrap, columns=("on", "model"), show="headings", height=8,
            style="Dark.Treeview",
        )
        self.tree.heading("on", text="启用")
        self.tree.heading("model", text="模型 ID")
        self.tree.column("on", width=sc(56), anchor="center", stretch=False)
        self.tree.column("model", width=sc(320), anchor="w")
        self.tree.grid(row=0, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(
            tree_wrap, orient="vertical", command=self.tree.yview,
            style="Dark.Vertical.TScrollbar",
        )
        scroll.grid(row=0, column=1, sticky="ns")
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.bind("<Button-1>", self._on_tree_click)

        self.refresh()

    # ------------------------------------------------------------------ 数据
    def refresh(self) -> None:
        self.providers = self.service.providers()
        self.listbox.delete(0, "end")
        for provider in self.providers:
            mark = "●" if provider.enabled else "○"
            self.listbox.insert("end", f"{mark} {provider.name}")
        if self.providers and not self.current_id:
            self.listbox.selection_set(0)
            self._load(self.providers[0])

    def _load(self, provider: Provider) -> None:
        self.current_id = provider.id
        self.name_entry.set(provider.name)
        self.url_entry.set(provider.base_url)
        self.key_entry.set("")
        self.key_entry.entry.configure(show="•")
        hint = f"Key：{provider.masked_key() or '未设置'}"
        if provider.status == "ok":
            hint += " · 上次连接正常"
        elif provider.last_error:
            hint += f" · 上次失败：{provider.last_error[:60]}"
        self.status.configure(text=hint)
        self._refresh_models(provider.id)

    def _refresh_models(self, provider_id: str) -> None:
        self.tree.delete(*self.tree.get_children())
        for model in self.service.store.list_models(provider_id):
            self.tree.insert(
                "", "end", iid=model.model_id,
                values=("☑" if model.enabled else "☐", model.model_id),
                tags=() if model.available else ("gone",),
            )
        self.tree.tag_configure("gone", foreground=TEXT_MUTED)

    def _on_select(self, _event=None) -> None:
        selection = self.listbox.curselection()
        if not selection:
            return
        index = selection[0]
        if index < len(self.providers):
            provider = self.providers[index]
            if provider.id != self.current_id:
                self._load(provider)

    def _on_new(self) -> None:
        self.current_id = ""
        self.name_entry.set("")
        self.url_entry.set("https://api.deepseek.com/v1")
        self.key_entry.set("")
        self.status.configure(text="新建：填名称、Base URL、Key，然后保存")
        self.listbox.selection_clear(0, "end")
        self.tree.delete(*self.tree.get_children())

    def _collect(self) -> Provider:
        provider = Provider(
            id=self.current_id,
            name=self.name_entry.get().strip(),
            base_url=self.url_entry.get().strip(),
            api_key=self.key_entry.get().strip(),
        )
        return provider

    def _on_save(self) -> None:
        try:
            provider = self.service.save_provider(self._collect())
        except ChatError as exc:
            messagebox.showerror("保存失败", str(exc))
            return
        self.current_id = provider.id
        self.refresh()
        self.page.refresh_providers()
        self.status.configure(text=f"已保存：{provider.name}")

    def _on_delete(self) -> None:
        if not self.current_id:
            return
        if not messagebox.askyesno("删除供应商", "确认删除这个供应商和它的模型配置？"):
            return
        self.service.delete_provider(self.current_id)
        self.current_id = ""
        self.refresh()
        self.page.refresh_providers()

    def _on_test(self) -> None:
        if not self.current_id:
            self._on_save()
        if not self.current_id:
            return
        self.status.configure(text="测试中…", fg=AMBER)
        self.update_idletasks()
        try:
            message = self.service.test_provider(self.current_id)
        except ChatError as exc:
            self.status.configure(text=f"⛔ {exc}", fg=RED)
            return
        self.status.configure(text=f"✅ {message}", fg=GREEN)
        self._refresh_models(self.current_id)

    def _on_sync(self) -> None:
        if not self.current_id:
            self._on_save()
        if not self.current_id:
            return
        self.status.configure(text="拉取模型…", fg=AMBER)
        self.update_idletasks()
        try:
            count = self.service.sync_models(self.current_id)
        except ChatError as exc:
            self.status.configure(text=f"⛔ {exc}", fg=RED)
            return
        self.status.configure(text=f"✅ 拉到 {count} 个模型", fg=GREEN)
        self._refresh_models(self.current_id)
        self.page.refresh_providers()

    def _on_tree_click(self, event):
        if self.tree.identify_column(event.x) != "#1":
            return None
        row = self.tree.identify_row(event.y)
        if not row:
            return None
        values = list(self.tree.item(row, "values"))
        current = values[0] == "☑"
        self.service.store.set_model_enabled(self.current_id, row, not current)
        self.tree.set(row, "on", "☐" if current else "☑")
        self.page.refresh_providers()
        return "break"
