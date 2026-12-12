"""
Tests for Hope's non-GUI parts. Run with:  python -m pytest -q

They need no API key and no network: Claude is replaced by a fake client.
"""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from hope import config  # noqa: E402
from hope.assistant import MAX_DOC_CHARS, Assistant, AssistantError  # noqa: E402
from hope.extract import UnsupportedFileError, load_document  # noqa: E402
from hope.speech import split_into_chunks  # noqa: E402


# ------------------------------------------------------------ sample files
@pytest.fixture
def txt_file(tmp_path):
    p = tmp_path / "note.txt"
    p.write_text("Hello there. This is Hope!\n\nSecond paragraph?", encoding="utf-8")
    return p


@pytest.fixture
def pdf_file(tmp_path):
    from reportlab.pdfgen import canvas

    p = tmp_path / "invoice.pdf"
    c = canvas.Canvas(str(p))
    c.drawString(72, 720, "Invoice 42: total due 1500 rupees by 20 December.")
    c.showPage()
    c.drawString(72, 720, "Page two says thank you.")
    c.save()
    return p


@pytest.fixture
def blank_pdf(tmp_path):
    from reportlab.pdfgen import canvas

    p = tmp_path / "scan.pdf"
    c = canvas.Canvas(str(p))
    c.rect(100, 100, 200, 200)  # a drawing but no text, like a scanned page
    c.save()
    return p


@pytest.fixture
def docx_file(tmp_path):
    import docx

    p = tmp_path / "letter.docx"
    d = docx.Document()
    d.add_paragraph("Dear Sam,")
    d.add_paragraph("Please review the attached plan.")
    table = d.add_table(rows=2, cols=2)
    table.cell(0, 0).text, table.cell(0, 1).text = "Item", "Cost"
    table.cell(1, 0).text, table.cell(1, 1).text = "Boxes", "300"
    d.save(p)
    return p


# ------------------------------------------------------------- extraction
def test_text_file(txt_file):
    doc = load_document(txt_file)
    assert doc.kind == "text"
    assert "This is Hope!" in doc.text


def test_windows_encodings(tmp_path):
    p = tmp_path / "old.txt"
    p.write_bytes("café – naïve".encode("cp1252"))
    assert load_document(p).text == "café – naïve"
    p2 = tmp_path / "notepad.txt"
    p2.write_text("unicode ✓", encoding="utf-16")
    assert load_document(p2).text == "unicode ✓"


def test_pdf(pdf_file):
    doc = load_document(pdf_file)
    assert doc.kind == "pdf" and doc.pages == 2
    assert "total due 1500 rupees" in doc.text
    assert "[Page 2]" in doc.text
    assert not doc.warnings


def test_scanned_pdf_warns(blank_pdf):
    doc = load_document(blank_pdf)
    assert not doc.has_text
    assert doc.warnings and "scanned" in doc.warnings[0]


def test_docx_with_table(docx_file):
    doc = load_document(docx_file)
    assert "Dear Sam," in doc.text
    assert "Boxes | 300" in doc.text


def test_unsupported(tmp_path):
    for name in ("pic.png", "old.doc"):
        p = tmp_path / name
        p.write_bytes(b"x")
        with pytest.raises(UnsupportedFileError):
            load_document(p)
    with pytest.raises(UnsupportedFileError):
        load_document(tmp_path / "missing.txt")


# ---------------------------------------------------------------- speech
def test_chunks_keep_positions():
    text = "First sentence. Second one!\nThird line without dot"
    chunks = split_into_chunks(text)
    assert [c.text.strip() for c in chunks] == ["First sentence.", "Second one!", "Third line without dot"]
    for c in chunks:  # offsets point back at the same text (used for highlighting)
        assert text[c.start:c.end] == c.text


def test_long_sentence_is_split():
    chunks = split_into_chunks("word " * 300, max_len=100)
    assert all(len(c.text) <= 100 for c in chunks)
    assert "".join(c.text for c in chunks) == "word " * 300


# ------------------------------------------------------------- assistant
class FakeStream:
    """Mimics the SDK's MessageStream just enough for Assistant.ask()."""

    def __init__(self, pieces, stop_reason="end_turn"):
        self.pieces = pieces
        self.stop_reason = stop_reason

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    @property
    def text_stream(self):
        yield from self.pieces

    def get_final_message(self):
        block = SimpleNamespace(type="text", text="".join(self.pieces))
        return SimpleNamespace(stop_reason=self.stop_reason, content=[block])


class FakeClient:
    def __init__(self, pieces=("The total ", "is 1500 rupees."), stop_reason="end_turn"):
        self.calls = []
        self.pieces, self.stop_reason = pieces, stop_reason
        self.beta = SimpleNamespace(messages=SimpleNamespace(stream=self._stream))

    def _stream(self, **kwargs):
        self.calls.append(kwargs)
        return FakeStream(self.pieces, self.stop_reason)


def test_missing_key_gives_friendly_error(pdf_file):
    assistant = Assistant(api_key=None)
    assistant.set_document(load_document(pdf_file))
    with pytest.raises(AssistantError, match="API key"):
        list(assistant.ask("What is the total?"))


def test_ask_sends_document_and_keeps_history(pdf_file):
    client = FakeClient()
    assistant = Assistant(api_key=None, client=client)
    assistant.set_document(load_document(pdf_file))

    answer = "".join(assistant.ask("What is the total?"))
    assert answer == "The total is 1500 rupees."

    call = client.calls[0]
    assert call["model"] == "claude-opus-5-5"
    doc_block = call["system"][-1]
    assert "total due 1500 rupees" in doc_block["text"]
    assert doc_block["cache_control"] == {"type": "ephemeral"}
    assert call["fallbacks"] == "default"

    list(assistant.ask("And when is it due?"))
    second = client.calls[1]["messages"]
    assert [m["role"] for m in second] == ["user", "assistant", "user"]
    assert second[0]["content"] == "What is the total?"
    # the system prompt is identical across turns (keeps the cache warm)
    assert client.calls[1]["system"] == call["system"]


def test_scanned_pdf_is_sent_as_file(blank_pdf):
    client = FakeClient()
    assistant = Assistant(api_key=None, client=client)
    assistant.set_document(load_document(blank_pdf))
    list(assistant.ask("What is this?"))
    content = client.calls[0]["messages"][0]["content"]
    assert content[0]["type"] == "document"
    assert content[0]["source"]["media_type"] == "application/pdf"


def test_long_document_is_truncated_with_note(tmp_path):
    p = tmp_path / "big.txt"
    p.write_text("a" * (MAX_DOC_CHARS + 10), encoding="utf-8")
    client = FakeClient()
    assistant = Assistant(api_key=None, client=client)
    assistant.set_document(load_document(p))
    assert assistant.truncated
    list(assistant.ask("hi"))
    text = client.calls[0]["system"][-1]["text"]
    assert "only the first" in text and len(text) < MAX_DOC_CHARS + 1000


def test_refusal_is_reported(txt_file):
    assistant = Assistant(api_key=None, client=FakeClient(pieces=(), stop_reason="refusal"))
    assistant.set_document(load_document(txt_file))
    assert "declined" in "".join(assistant.ask("hi"))


def test_stop_keeps_partial_answer(txt_file):
    client = FakeClient(pieces=("one ", "two ", "three"))
    assistant = Assistant(api_key=None, client=client)
    assistant.set_document(load_document(txt_file))
    seen = []
    for piece in assistant.ask("hi", should_stop=lambda: len(seen) >= 1):
        seen.append(piece)
    assert seen == ["one "]
    assert assistant.history[-1] == {"role": "assistant", "content": "one"}


def test_new_document_resets_chat(txt_file, docx_file):
    assistant = Assistant(api_key=None, client=FakeClient())
    assistant.set_document(load_document(txt_file))
    list(assistant.ask("hi"))
    assistant.set_document(load_document(docx_file))
    assert assistant.history == []


# ---------------------------------------------------------------- config
def test_settings_round_trip(tmp_path, monkeypatch):
    path = tmp_path / "settings.json"
    assert config.load_settings(path)["speed"] == 1.0  # defaults on first run
    config.save_settings({"api_key": "saved-key", "speed": 1.5}, path)
    loaded = config.load_settings(path)
    assert loaded["speed"] == 1.5
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    assert config.resolve_api_key(loaded) == "saved-key"
    monkeypatch.setenv("ANTHROPIC_API_KEY", "env-key")
    assert config.resolve_api_key(loaded) == "env-key"


# ------------------------------------------------- read-aloud controls
def _run_speaker_checks(speech):
    """Play, pause part-way, resume, and check it reaches the end."""
    import time

    speaker = speech.Speaker()
    speaker.load("One. Two. Three. Four. Five. Six.")
    speaker.play()
    seen = set()
    deadline = time.time() + 3
    while speaker.index < 2 and time.time() < deadline:
        if speaker.poll() == "speaking":
            seen.add(speaker.index)
        time.sleep(0.05)
    speaker.pause()
    paused_at = speaker.index
    assert 2 <= paused_at < 6 and not speaker.is_speaking

    speaker.play()  # resume from the same sentence
    statuses = []
    deadline = time.time() + 5
    while time.time() < deadline:
        status = speaker.poll()
        statuses.append(status)
        if status == "speaking":
            seen.add(speaker.index)
        if status == "finished":
            break
        time.sleep(0.02)
    assert "finished" in statuses
    assert seen >= {0, 1, 5}  # every part was actually reached, not skipped
    speaker.stop()
    assert speaker.index == 0


class _SlowVoice:
    """A silent fake Windows (SAPI) voice: 0.2 s per sentence."""

    Rate = 0

    def Speak(self, text, flags):  # SAPI style: one blocking call per sentence
        import time
        assert flags == 16
        time.sleep(0.2)


@pytest.mark.skipif(sys.platform != "linux", reason="uses fork to share a fake voice with the helper process")
@pytest.mark.parametrize("backend", ["command", "sapi"])
def test_speaker_play_pause_resume(monkeypatch, backend):
    import multiprocessing as mp
    import types

    from hope import speech

    # "command": each sentence becomes `sleep 0.2` instead of a real voice.
    monkeypatch.setattr(speech, "speech_command", lambda text, speed: ["sleep", "0.2"])
    # "sapi": a fake comtypes that hands back a silent voice.
    fake_comtypes = types.ModuleType("comtypes")
    fake_client = types.ModuleType("comtypes.client")
    fake_client.CreateObject = lambda progid, dynamic=False: _SlowVoice()
    fake_comtypes.client = fake_client
    monkeypatch.setitem(sys.modules, "comtypes", fake_comtypes)
    monkeypatch.setitem(sys.modules, "comtypes.client", fake_client)
    monkeypatch.setattr(speech, "DEFAULT_BACKEND", backend)
    mp.set_start_method("fork", force=True)
    _run_speaker_checks(speech)


@pytest.mark.skipif(sys.platform != "linux", reason="checks for leftover Linux processes")
def test_pause_kills_running_voice(monkeypatch):
    import multiprocessing as mp
    import subprocess
    import time

    from hope import speech

    monkeypatch.setattr(speech, "speech_command", lambda text, speed: ["sleep", "7.77"])
    monkeypatch.setattr(speech, "DEFAULT_BACKEND", "command")
    mp.set_start_method("fork", force=True)
    speaker = speech.Speaker()
    speaker.load("A long sentence.")
    speaker.play()
    time.sleep(0.5)
    assert subprocess.run(["pgrep", "-f", "sleep 7.77"], capture_output=True).returncode == 0
    speaker.pause()
    time.sleep(0.3)
    assert subprocess.run(["pgrep", "-f", "sleep 7.77"], capture_output=True).returncode != 0


def test_sapi_rate_scale():
    from hope.speech import sapi_rate

    assert sapi_rate(1.0) == 0
    assert sapi_rate(2.0) == 6 and sapi_rate(0.5) == -6
