# Hope

Hope is a small desktop app for reading documents. Open a text file, PDF or
Word document and Hope will:

- show the text in a clean, large-font view
- **read it aloud** using your computer's own voices (works offline), with
  play, pause, stop, "read from cursor" and speed control
- let you **ask Claude questions** about the file in a chat panel
  (Summarize, Key points, Explain simply, or anything you type), and read
  Claude's answer aloud too

Built with Python and Tkinter. Tkinter ships with Python on Windows, so
there's no heavy GUI framework to install, and the same code runs on macOS and
Linux.

---

## What you need

- **Windows 10 or 11** (macOS and Linux also work, see below)
- **Python 3.12 or newer** from python.org, with Tkinter (included on Windows)
- The packages in `requirements.txt`: `anthropic`, `pypdf`, `python-docx`,
  `comtypes` (Windows voice) and `tkinterdnd2` (drag and drop)
- **Speakers or headphones** for read aloud (uses the voices built into your OS;
  on Linux install `espeak-ng`)
- **An Anthropic API key** only for the chat panel; reading and read aloud work
  without one, offline

---

## What each file does

| File | What it does |
|---|---|
| `run_hope.py` | Starts the app. `python run_hope.py [file]` |
| `run_hope.bat` | Double-click on Windows to start Hope without a console window |
| `build_windows.bat` | Builds a stand-alone `Hope.exe` with PyInstaller |
| `hope/main.py` | Entry point: reads the optional file path, starts the window |
| `hope/app.py` | The window: toolbar, document view, chat panel, settings dialog |
| `hope/extract.py` | Turns .txt / .pdf / .docx files into plain text |
| `hope/speech.py` | Read-aloud: splits text into sentences and speaks them one by one in a helper process |
| `hope/assistant.py` | Talks to Claude: sends the document + your question, streams the answer |
| `hope/config.py` | Saves your settings (API key, speed, font size) |
| `tests/test_hope.py` | Automatic tests (no API key or internet needed) |
| `requirements.txt` | Packages Hope needs; `requirements-dev.txt` adds test and build tools |

---

## Install on Windows (one time)

1. **Install Python 3.12** (or newer) from <https://www.python.org/downloads/>.
   In the installer, tick **"Add python.exe to PATH"**. Tkinter is included.
2. **Unzip Hope** somewhere, e.g. `C:\Users\<you>\Hope`.
3. Open **Command Prompt** in that folder (in File Explorer, type `cmd` in the
   address bar and press Enter), then run:

   ```bat
   py -m venv .venv
   .venv\Scripts\activate
   pip install -r requirements.txt
   ```

   The first line makes a private Python environment just for Hope (`.venv`),
   so these packages don't mix with anything else on your PC.

## Set your Anthropic API key

Reading aloud works without a key. Asking Claude needs one.

1. Get a key at <https://console.anthropic.com> → **API Keys** (this is the
   Claude developer Console, separate from a claude.ai subscription, and
   usage is billed per request).
2. In Hope, click **⚙ Settings**, paste the key, and press **Save**.

The key is saved on your PC in `C:\Users\<you>\.hope\settings.json`.
Prefer not to save it? Set an environment variable instead (Hope uses it first):

```bat
setx ANTHROPIC_API_KEY "your-key-here"
```

(Close and reopen Command Prompt afterwards.) Never share the key or put it in
the code.

## Run it

- Double-click **`run_hope.bat`**, or
- in Command Prompt: `.venv\Scripts\activate` then `python run_hope.py`
- open a file straight away: `python run_hope.py "C:\path\to\letter.pdf"`

**Using Hope**

- **Open file…** (Ctrl+O), or drag a file onto the window.
- **▶ Read aloud** / **⏸ Pause** / **⏹ Stop**; **F5** toggles read/pause.
  The sentence being read is highlighted.
- Click anywhere in the text, then **Read from cursor** to start there.
- **Speed**: 0.5x to 2x. **A− / A+** change the text size.
- Chat: type a question and press **Enter** (Shift+Enter for a new line), or
  use the quick buttons. **Stop** cuts an answer short, **New chat** forgets
  earlier questions, **🔊 Read answer** reads Claude's last answer aloud.

---

## Make it a real desktop app (Hope.exe)

```bat
build_windows.bat
```

This creates `dist\Hope\Hope.exe` (keep the whole `dist\Hope` folder together).
Then:

- **Desktop shortcut:** right-click `Hope.exe` → *Show more options* → *Send to*
  → *Desktop (create shortcut)*.
- **Open documents with Hope:** right-click any PDF/Word/text file → *Open with*
  → *Choose another app* → *Choose an app on your PC* → pick `Hope.exe`.
  Now whenever someone sends you a document, you can open it in Hope directly.

---

## How it works (the important ideas)

- **Text extraction** (`extract.py`): PDFs page by page with `pypdf`, Word
  paragraphs and tables with `python-docx`, text files with several encoding
  guesses (UTF-8, UTF-16, Windows-1252).
- **Read aloud** (`speech.py`): Hope speaks in a separate *process*, one
  sentence at a time, and highlights each sentence as it starts. Pausing stops
  that process and remembers the sentence; resuming starts again from it. On
  Windows it uses the built-in Windows voices directly (more voices: Settings →
  Time & language → Speech); on macOS the `say` command; on Linux `espeak-ng`.
- **Claude** (`assistant.py`): model `claude-opus-5-5`. The document goes in
  the system prompt with *prompt caching*, so follow-up questions on the same
  file are faster and cheaper. Answers stream in word by word on a background
  thread so the window never freezes. The conversation history is only ever
  appended to, which keeps the cache valid.
  - Very long documents: Claude gets the first 600,000 characters (about
    150k tokens) and Hope tells you when that happens. Change `MAX_DOC_CHARS`
    in `assistant.py` to raise or lower it.
  - Scanned PDFs with no text can't be read aloud, but Hope sends the PDF
    itself to Claude so you can still ask about it (up to 32 MB).
  - If Claude's safety checks decline a question, Hope asks Anthropic to retry
    on its default fallback model (`fallbacks="default"`); if that also
    declines, the chat says so.

## Limits

- Old `.doc` files aren't supported: save them as `.docx` in Word first.
- Password-protected PDFs aren't supported.
- Each question re-sends the document (cached copies are much cheaper), so
  questions about very large files cost more.

## Run the tests

```bat
pip install -r requirements-dev.txt
python -m pytest -q
```

## License

MIT. See `LICENSE`.
