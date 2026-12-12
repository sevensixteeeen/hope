"""
app.py - Hope's window (built with Tkinter, which ships with Python).

Layout
------
  [ toolbar: Open | Read Pause Stop | Speed | Read from cursor | A- A+ | Settings ]
  [ document text (left)          |  chat with Claude (right)                   ]
  [ status bar                                                                   ]

Two things run in the background so the window never freezes:
  * read-aloud runs in its own process (see speech.py)
  * Claude's answers stream in on a worker thread and are handed to the
    window through a queue, which the window checks every 50 ms.
"""

from __future__ import annotations

import os
import queue
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from tkinter.scrolledtext import ScrolledText

from . import config
from .assistant import Assistant, AssistantError
from .extract import SUPPORTED_EXTENSIONS, Document, UnsupportedFileError, load_document
from .speech import Speaker

# Drag and drop is optional: it needs the small `tkinterdnd2` package.
try:
    from tkinterdnd2 import DND_FILES, TkinterDnD
    HAS_DND = True
except ImportError:  # app still works, just without drag and drop
    HAS_DND = False

SPEEDS = ["0.5x", "0.75x", "1x", "1.25x", "1.5x", "1.75x", "2x"]
QUICK_QUESTIONS = {
    "Summarize": "Summarize this document in a few short paragraphs.",
    "Key points": "List the key points and any dates, amounts or actions I need to take.",
    "Explain simply": "Explain this document in simple, everyday language.",
}
POLL_MS = 50


class HopeApp:
    def __init__(self, root: tk.Tk, initial_file: str | None = None) -> None:
        self.root = root
        self.settings = config.load_settings()
        self.assistant = Assistant(api_key=config.resolve_api_key(self.settings))
        self.speaker = Speaker()
        self.speaker.speed = float(self.settings.get("speed", 1.0))
        self.document: Document | None = None
        self.reading = "document"  # what the speaker holds: "document" or "answer"
        self.last_answer = ""

        # Chat worker -> window messages: ("text", str) / ("error", str) / ("done", None)
        self._chat_queue: queue.Queue = queue.Queue()
        self._chat_busy = False
        self._stop_answer = threading.Event()

        self._build_ui()
        self._enable_drag_and_drop()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.after(POLL_MS, self._poll)

        if initial_file:  # e.g. "Open with > Hope" in Windows Explorer
            self.root.after(100, lambda: self.open_file(initial_file))

    # =================================================================== UI
    def _build_ui(self) -> None:
        self.root.title("Hope - document reader")
        self.root.geometry("1150x700")
        self.root.minsize(800, 500)
        font_size = int(self.settings.get("font_size", 12))
        self.text_font = ("Segoe UI", font_size)

        # ---- toolbar
        bar = ttk.Frame(self.root, padding=(8, 6))
        bar.pack(side=tk.TOP, fill=tk.X)
        ttk.Button(bar, text="Open file…", command=self.choose_file).pack(side=tk.LEFT)
        ttk.Separator(bar, orient=tk.VERTICAL).pack(side=tk.LEFT, fill=tk.Y, padx=8)
        self.play_btn = ttk.Button(bar, text="▶ Read aloud", command=self.play_document)
        self.play_btn.pack(side=tk.LEFT)
        ttk.Button(bar, text="⏸ Pause", command=self.pause).pack(side=tk.LEFT, padx=2)
        ttk.Button(bar, text="⏹ Stop", command=self.stop).pack(side=tk.LEFT)
        ttk.Button(bar, text="Read from cursor", command=self.read_from_cursor).pack(side=tk.LEFT, padx=(8, 0))
        ttk.Label(bar, text="Speed").pack(side=tk.LEFT, padx=(12, 4))
        self.speed_var = tk.StringVar(value=_speed_label(self.speaker.speed))
        speed_box = ttk.Combobox(bar, textvariable=self.speed_var, values=SPEEDS, width=6, state="readonly")
        speed_box.pack(side=tk.LEFT)
        speed_box.bind("<<ComboboxSelected>>", self._on_speed_change)
        ttk.Separator(bar, orient=tk.VERTICAL).pack(side=tk.LEFT, fill=tk.Y, padx=8)
        ttk.Button(bar, text="A−", width=3, command=lambda: self._change_font(-1)).pack(side=tk.LEFT)
        ttk.Button(bar, text="A+", width=3, command=lambda: self._change_font(+1)).pack(side=tk.LEFT, padx=2)
        ttk.Button(bar, text="⚙ Settings", command=self.open_settings).pack(side=tk.RIGHT)

        # ---- status bar (packed before the main area so it always stays visible)
        self.status = tk.StringVar(value="Open a file to start.")
        ttk.Label(self.root, textvariable=self.status, anchor=tk.W, padding=(8, 2)).pack(side=tk.BOTTOM, fill=tk.X)

        # ---- main area: document | chat
        panes = ttk.PanedWindow(self.root, orient=tk.HORIZONTAL)
        panes.pack(fill=tk.BOTH, expand=True, padx=8, pady=(0, 4))

        doc_frame = ttk.Frame(panes)
        self.doc_title = ttk.Label(doc_frame, text="No file open", font=("Segoe UI", 11, "bold"))
        self.doc_title.pack(anchor=tk.W, pady=(0, 4))
        self.doc_text = ScrolledText(doc_frame, wrap=tk.WORD, font=self.text_font, padx=10, pady=10,
                                     width=40, height=10)
        self.doc_text.pack(fill=tk.BOTH, expand=True)
        self.doc_text.tag_configure("reading", background="#fff1a8")
        self.doc_text.bind("<Key>", self._block_typing)  # read-only, but selectable
        self._set_doc_text(self._welcome_text())
        panes.add(doc_frame, weight=3)

        chat_frame = ttk.Frame(panes)
        header = ttk.Frame(chat_frame)
        header.pack(fill=tk.X, pady=(0, 4))
        ttk.Label(header, text="Ask Claude about this file", font=("Segoe UI", 11, "bold")).pack(side=tk.LEFT)
        ttk.Button(header, text="New chat", command=self.new_chat).pack(side=tk.RIGHT)
        ttk.Button(header, text="🔊 Read answer", command=self.read_last_answer).pack(side=tk.RIGHT, padx=4)

        self.chat_log = ScrolledText(chat_frame, wrap=tk.WORD, font=self.text_font, padx=10, pady=10,
                                     width=30, height=10, state=tk.DISABLED)
        self.chat_log.tag_configure("you", foreground="#1a5fb4", font=(self.text_font[0], self.text_font[1], "bold"))
        self.chat_log.tag_configure("claude_label", foreground="#7a3e9d", font=(self.text_font[0], self.text_font[1], "bold"))
        self.chat_log.tag_configure("note", foreground="#777777", font=(self.text_font[0], self.text_font[1] - 1, "italic"))
        self.chat_log.tag_configure("error", foreground="#c01c28")

        # The question box and quick buttons are packed at the BOTTOM first, so
        # the chat log (packed last) takes whatever room is left.
        entry_row = ttk.Frame(chat_frame)
        entry_row.pack(side=tk.BOTTOM, fill=tk.X, pady=(4, 0))
        buttons = ttk.Frame(entry_row)
        buttons.pack(side=tk.RIGHT, fill=tk.Y, padx=(6, 0))
        self.ask_btn = ttk.Button(buttons, text="Ask", command=self.ask_from_box)
        self.ask_btn.pack(fill=tk.X)
        ttk.Button(buttons, text="Stop", command=self._stop_answer.set).pack(fill=tk.X, pady=(4, 0))
        self.question = tk.Text(entry_row, height=3, width=20, wrap=tk.WORD, font=self.text_font)
        self.question.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self.question.bind("<Return>", self._on_enter)  # Enter sends, Shift+Enter = new line

        quick = ttk.Frame(chat_frame)
        quick.pack(side=tk.BOTTOM, fill=tk.X, pady=(6, 2))
        for label, prompt in QUICK_QUESTIONS.items():
            ttk.Button(quick, text=label, command=lambda p=prompt: self.ask(p)).pack(side=tk.LEFT, padx=(0, 4))

        self.chat_log.pack(fill=tk.BOTH, expand=True)
        panes.add(chat_frame, weight=2)

        # ---- keyboard shortcuts
        self.root.bind("<Control-o>", lambda e: self.choose_file())
        self.root.bind("<F5>", lambda e: self.toggle_play())

        if not self.assistant._api_key:
            self._chat_note("Tip: add your Anthropic API key in ⚙ Settings to ask Claude questions.")

    def _welcome_text(self) -> str:
        drop = "drag a file onto this window, or " if HAS_DND else ""
        return (
            "Welcome to Hope.\n\n"
            f"To start, {drop}click “Open file…” (or press Ctrl+O).\n\n"
            "Hope opens text files, PDFs and Word (.docx) documents. It can read them "
            "aloud to you, and you can ask Claude questions about them on the right.\n\n"
            "Shortcuts: F5 = read / pause, Enter = send question, Shift+Enter = new line."
        )

    def _enable_drag_and_drop(self) -> None:
        if not HAS_DND:
            return
        for widget in (self.doc_text, self.chat_log):
            widget.drop_target_register(DND_FILES)
            widget.dnd_bind("<<Drop>>", self._on_drop)

    def _on_drop(self, event) -> None:
        # Tk gives a list like "{C:/My Files/a.pdf} C:/b.txt"; splitlist handles the braces.
        files = self.root.tk.splitlist(event.data)
        if files:
            self.open_file(files[0])

    # ============================================================ open file
    def choose_file(self) -> None:
        patterns = " ".join(f"*{ext}" for ext in sorted(SUPPORTED_EXTENSIONS))
        path = filedialog.askopenfilename(
            title="Open a document",
            filetypes=[("Documents", patterns), ("PDF", "*.pdf"), ("Word", "*.docx"), ("Text", "*.txt"), ("All files", "*.*")],
        )
        if path:
            self.open_file(path)

    def open_file(self, path: str) -> None:
        self.status.set(f"Opening {Path(path).name}…")
        self.root.update_idletasks()
        try:
            doc = load_document(path)
        except UnsupportedFileError as exc:
            messagebox.showerror("Hope can't open this file", str(exc))
            self.status.set("Couldn't open that file.")
            return

        self.stop()
        self.document = doc
        self.assistant.set_document(doc)
        self.reading = "document"
        self.speaker.load(doc.text)

        self.doc_title.config(text=doc.name)
        self.root.title(f"Hope - {doc.name}")
        self._set_doc_text(doc.text if doc.has_text else "(No readable text in this file.)")
        self._clear_chat()
        for warning in doc.warnings:
            self._chat_note(warning)
        if self.assistant.truncated:
            self._chat_note("This document is very long, so Claude will only see the first part of it.")
        if not self.assistant._api_key:
            self._chat_note("Tip: add your Anthropic API key in ⚙ Settings to ask Claude questions.")

        words = len(doc.text.split())
        pages = f", {doc.pages} page{'s' if doc.pages != 1 else ''}" if doc.pages else ""
        self.status.set(f"{doc.name}: {words:,} words{pages}. Press ▶ to listen or ask a question.")

    def _set_doc_text(self, text: str) -> None:
        # The document box is "read-only" but still lets you click to place the
        # cursor (for Read from cursor) and select/copy text: we just block typing.
        self.doc_text.config(state=tk.NORMAL)
        self.doc_text.delete("1.0", tk.END)
        self.doc_text.insert("1.0", text)
        self.doc_text.mark_set(tk.INSERT, "1.0")

    @staticmethod
    def _block_typing(event):
        # Allow copy (Ctrl+C), select-all, and arrow keys; ignore everything else.
        if event.state & 0x4 and event.keysym.lower() in ("c", "a"):
            return None
        if event.keysym in ("Left", "Right", "Up", "Down", "Home", "End", "Prior", "Next"):
            return None
        return "break"

    # ========================================================== read aloud
    def play_document(self) -> None:
        if not self.document or not self.document.has_text:
            self.status.set("Open a file with text first.")
            return
        if self.reading != "document":  # we were reading an answer: switch back
            self.speaker.load(self.document.text)
            self.reading = "document"
        self.speaker.play()
        self.status.set("Reading aloud…")

    def toggle_play(self) -> None:
        if self.speaker.is_speaking:
            self.pause()
        else:
            self.play_document() if self.reading == "document" else self._play_answer()

    def pause(self) -> None:
        self.speaker.pause()
        self.status.set("Paused. Press ▶ to continue.")

    def stop(self) -> None:
        self.speaker.stop()
        self.doc_text.tag_remove("reading", "1.0", tk.END)
        self.status.set("Stopped.")

    def read_from_cursor(self) -> None:
        if not self.document or not self.document.has_text:
            return
        if self.reading != "document":
            self.speaker.load(self.document.text)
            self.reading = "document"
        # How many characters from the start is the cursor? (Tk returns a tuple
        # on older Pythons and a plain number on newer ones.)
        counted = self.doc_text.count("1.0", tk.INSERT, "chars")
        offset = counted[0] if isinstance(counted, tuple) else (counted or 0)
        self.speaker.play(from_index=self.speaker.chunk_at(offset))
        self.status.set("Reading aloud from the cursor…")

    def read_last_answer(self) -> None:
        if not self.last_answer:
            self.status.set("No answer to read yet.")
            return
        self.speaker.load(self.last_answer)
        self.reading = "answer"
        self.doc_text.tag_remove("reading", "1.0", tk.END)
        self._play_answer()

    def _play_answer(self) -> None:
        self.speaker.play()
        self.status.set("Reading Claude's answer aloud…")

    def _on_speed_change(self, _event=None) -> None:
        speed = float(self.speed_var.get().rstrip("x"))
        self.speaker.set_speed(speed)
        self.settings["speed"] = speed
        config.save_settings(self.settings)

    def _highlight_current_sentence(self) -> None:
        self.doc_text.tag_remove("reading", "1.0", tk.END)
        chunk = self.speaker.current_chunk
        if self.reading != "document" or chunk is None:
            return
        start, end = f"1.0+{chunk.start}c", f"1.0+{chunk.end}c"
        self.doc_text.tag_add("reading", start, end)
        self.doc_text.see(start)

    # ============================================================ chat
    def _on_enter(self, event):
        if event.state & 0x1:  # Shift held: normal new line
            return None
        self.ask_from_box()
        return "break"

    def ask_from_box(self) -> None:
        question = self.question.get("1.0", tk.END).strip()
        if question:
            self.question.delete("1.0", tk.END)
            self.ask(question)

    def ask(self, question: str) -> None:
        if self._chat_busy:
            self.status.set("Claude is still answering. Press Stop to cut it short.")
            return
        if self.document is None:
            self._chat_note("Open a file first, then ask about it.")
            return

        self._chat_write("You\n", "you")
        self._chat_write(question + "\n\n")
        self._chat_write("Claude\n", "claude_label")
        self._chat_busy = True
        self._stop_answer.clear()
        self.ask_btn.config(state=tk.DISABLED)
        self.status.set("Claude is thinking…")
        self._current_answer: list[str] = []

        # The network call runs on a background thread so the window stays responsive.
        threading.Thread(target=self._chat_worker, args=(question,), daemon=True).start()

    def _chat_worker(self, question: str) -> None:
        try:
            for piece in self.assistant.ask(question, should_stop=self._stop_answer.is_set):
                self._chat_queue.put(("text", piece))
        except AssistantError as exc:
            self._chat_queue.put(("error", str(exc)))
        except Exception as exc:  # anything unexpected: show it rather than crash
            self._chat_queue.put(("error", f"Unexpected error: {exc}"))
        self._chat_queue.put(("done", None))

    def new_chat(self) -> None:
        self.assistant.reset_conversation()
        self._clear_chat()
        self._chat_note("Started a new conversation about this file.")

    def _chat_write(self, text: str, tag: str | None = None) -> None:
        self.chat_log.config(state=tk.NORMAL)
        self.chat_log.insert(tk.END, text, tag or ())
        self.chat_log.see(tk.END)
        self.chat_log.config(state=tk.DISABLED)

    def _chat_note(self, text: str) -> None:
        self._chat_write(text + "\n\n", "note")

    def _clear_chat(self) -> None:
        self.chat_log.config(state=tk.NORMAL)
        self.chat_log.delete("1.0", tk.END)
        self.chat_log.config(state=tk.DISABLED)
        self.last_answer = ""

    # ============================================================ settings
    def open_settings(self) -> None:
        win = tk.Toplevel(self.root)
        win.title("Hope settings")
        win.transient(self.root)
        win.resizable(False, False)
        frame = ttk.Frame(win, padding=16)
        frame.pack(fill=tk.BOTH, expand=True)

        ttk.Label(frame, text="Anthropic API key").grid(row=0, column=0, sticky=tk.W)
        key_var = tk.StringVar(value=self.settings.get("api_key", ""))
        entry = ttk.Entry(frame, textvariable=key_var, show="•", width=50)
        entry.grid(row=1, column=0, columnspan=2, sticky=tk.EW, pady=(2, 4))
        show_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(frame, text="Show key", variable=show_var,
                        command=lambda: entry.config(show="" if show_var.get() else "•")).grid(row=2, column=0, sticky=tk.W)
        hint = ("Get a key at console.anthropic.com > API Keys. It is saved on this computer in\n"
                f"{config.CONFIG_FILE}")
        if os.environ.get("ANTHROPIC_API_KEY"):
            hint += "\n(The ANTHROPIC_API_KEY environment variable is set and takes priority.)"
        ttk.Label(frame, text=hint, foreground="#666").grid(row=3, column=0, columnspan=2, sticky=tk.W, pady=(6, 12))

        def save() -> None:
            self.settings["api_key"] = key_var.get().strip()
            config.save_settings(self.settings)
            self.assistant.set_api_key(config.resolve_api_key(self.settings))
            self.status.set("Settings saved.")
            win.destroy()

        ttk.Button(frame, text="Save", command=save).grid(row=4, column=1, sticky=tk.E)
        ttk.Button(frame, text="Cancel", command=win.destroy).grid(row=4, column=0, sticky=tk.W)
        entry.focus_set()

    def _change_font(self, delta: int) -> None:
        size = max(8, min(28, int(self.settings.get("font_size", 12)) + delta))
        self.settings["font_size"] = size
        config.save_settings(self.settings)
        family = self.text_font[0]
        self.text_font = (family, size)
        for widget in (self.doc_text, self.chat_log, self.question):
            widget.config(font=self.text_font)

    # ============================================================ timer loop
    def _poll(self) -> None:
        """Runs every 50 ms: update read-aloud progress and stream chat text."""
        status = self.speaker.poll()
        if status == "speaking":
            self._highlight_current_sentence()
        elif status == "finished":
            self.doc_text.tag_remove("reading", "1.0", tk.END)
            self.status.set("Finished reading.")
        elif status == "error":
            self.status.set("Read-aloud failed. Is a text-to-speech voice installed?")

        try:
            while True:
                kind, value = self._chat_queue.get_nowait()
                if kind == "text":
                    self._current_answer.append(value)
                    self._chat_write(value)
                elif kind == "error":
                    self._chat_write(value + "\n", "error")
                elif kind == "done":
                    self._chat_write("\n\n")
                    self.last_answer = "".join(self._current_answer).strip()
                    self._chat_busy = False
                    self.ask_btn.config(state=tk.NORMAL)
                    self.status.set("Ready." if not self._stop_answer.is_set() else "Answer stopped.")
        except queue.Empty:
            pass
        self.root.after(POLL_MS, self._poll)

    def _on_close(self) -> None:
        self.speaker.shutdown()
        self.root.destroy()


def _speed_label(speed: float) -> str:
    label = f"{speed:g}x"
    return label if label in SPEEDS else "1x"


def run(initial_file: str | None = None) -> None:
    root = TkinterDnD.Tk() if HAS_DND else tk.Tk()
    try:
        ttk.Style(root).theme_use("vista")  # native look on Windows
    except tk.TclError:
        pass
    HopeApp(root, initial_file)
    root.mainloop()
