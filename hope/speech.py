"""
speech.py - read text aloud with the computer's own (offline) voices.

How it works
------------
* The text is split into sentences ("chunks").
* A separate *process* speaks the chunks one by one and reports back which
  chunk it is on. (Text-to-speech engines block while they talk and can't be
  interrupted reliably from another thread, but a process can always be
  stopped instantly.)
* Pause  = stop the process and remember the current sentence.
* Resume = start a new process from that sentence.
* Stop   = stop the process and go back to the start.

Voices
------
Each sentence is spoken with one blocking call, so the highlight always
matches what you hear:
* Windows: the built-in Windows voices (SAPI), called directly through
  `comtypes`. (An earlier version used the pyttsx3 library, which has a known
  Windows bug: after the first sentence it silently skips the rest.)
* macOS: the built-in `say` command.
* Linux: `espeak-ng` (or `espeak`), e.g. `sudo apt install espeak-ng`.
"""

from __future__ import annotations

import math
import multiprocessing as mp
import os
import queue
import re
import shutil
import signal
import subprocess
import sys
from dataclasses import dataclass

# Words per minute for the macOS/Linux commands. 1.0x speed in the app = this value.
BASE_RATE = 180

# Which engine to use: "sapi" (Windows voices via comtypes) or "command" (say / espeak).
DEFAULT_BACKEND = "sapi" if sys.platform == "win32" else "command"

# SAPI flag: treat text as plain text, not as XML markup (so "<" etc. are read normally).
SVSF_IS_NOT_XML = 16


@dataclass
class Chunk:
    text: str
    start: int  # character offset in the full text (used for highlighting)
    end: int


def split_into_chunks(text: str, max_len: int = 400) -> list[Chunk]:
    """Split text into sentence-sized pieces, remembering where each one sits.

    We split after . ! ? or at line breaks. Very long sentences are cut at
    `max_len` so pause/resume never has to repeat a huge block.
    """
    chunks: list[Chunk] = []
    # A "sentence" = shortest run of text ending in .!? (plus quotes) or a newline.
    for match in re.finditer(r"[^.!?\n]*(?:[.!?]+[\"')\]]*|\n|$)", text):
        piece = match.group()
        if not piece.strip():
            continue
        start = match.start()
        while len(piece) > max_len:  # cut very long pieces at a space
            cut = piece.rfind(" ", 0, max_len)
            cut = cut if cut > 0 else max_len
            chunks.append(Chunk(piece[:cut], start, start + cut))
            piece, start = piece[cut:], start + cut
        chunks.append(Chunk(piece, start, start + len(piece)))
    return [c for c in chunks if c.text.strip()]


def sapi_rate(speed: float) -> int:
    """Convert 0.5x..2x into SAPI's -10..10 scale (0 = normal, +10 is about 3x faster)."""
    return max(-10, min(10, round(10 * math.log(speed) / math.log(3))))


def _speak_with_sapi(chunks: list[str], first_index: int, speed: float, progress: mp.Queue) -> None:
    """Windows: one SAPI voice object, one blocking Speak() call per sentence."""
    import comtypes.client  # pip install comtypes (in requirements.txt)

    # dynamic=True talks to SAPI without generating wrapper files (works in Hope.exe too).
    voice = comtypes.client.CreateObject("SAPI.SpVoice", dynamic=True)
    voice.Rate = sapi_rate(speed)
    for index in range(first_index, len(chunks)):
        progress.put(("speaking", index))  # report BEFORE speaking, so the highlight matches the voice
        voice.Speak(chunks[index], SVSF_IS_NOT_XML)  # returns only when the sentence is finished


def speech_command(text: str, speed: float) -> list[str]:
    """The command that speaks one sentence on macOS / Linux."""
    wpm = str(int(BASE_RATE * speed))
    if sys.platform == "darwin":
        return ["say", "-r", wpm, text]
    for program in ("espeak-ng", "espeak"):
        if shutil.which(program):
            return [program, "-s", wpm, text]
    raise RuntimeError("No speech program found. On Linux install one: sudo apt install espeak-ng")


def _speak_with_command(chunks: list[str], first_index: int, speed: float, progress: mp.Queue) -> None:
    """macOS/Linux: run the speech command once per sentence and wait for it."""
    current: list[subprocess.Popen] = []

    def stop(_signum, _frame):
        # Pause/Stop terminates this process; take the running `say`/`espeak` with it.
        for proc in current:
            if proc.poll() is None:
                proc.kill()
        os._exit(0)

    signal.signal(signal.SIGTERM, stop)
    for index in range(first_index, len(chunks)):
        progress.put(("speaking", index))
        proc = subprocess.Popen(speech_command(chunks[index], speed),
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        current[:] = [proc]
        proc.wait()


def _speaker_process(chunks: list[str], first_index: int, speed: float, backend: str, progress: mp.Queue) -> None:
    """Runs in the child process: speak chunks[first_index:] and report progress."""
    speak = _speak_with_sapi if backend == "sapi" else _speak_with_command
    speak(chunks, first_index, speed, progress)
    progress.put(("finished", len(chunks)))


class Speaker:
    """Controls read-aloud. Call `poll()` regularly (the GUI does this)."""

    def __init__(self) -> None:
        self.chunks: list[Chunk] = []
        self.index = 0             # which sentence we're on
        self.speed = 1.0           # 0.5x .. 2.0x
        self.backend = DEFAULT_BACKEND
        self._process: mp.Process | None = None
        self._progress: mp.Queue | None = None

    # ---- state -----------------------------------------------------------
    @property
    def is_speaking(self) -> bool:
        return self._process is not None and self._process.is_alive()

    @property
    def current_chunk(self) -> Chunk | None:
        if 0 <= self.index < len(self.chunks):
            return self.chunks[self.index]
        return None

    # ---- controls --------------------------------------------------------
    def load(self, text: str) -> None:
        self.stop()
        self.chunks = split_into_chunks(text)

    def play(self, from_index: int | None = None) -> None:
        """Start (or resume) reading. `from_index` jumps to a given sentence."""
        if not self.chunks:
            return
        self._kill()
        if from_index is not None:
            self.index = max(0, min(from_index, len(self.chunks) - 1))
        if self.index >= len(self.chunks):  # finished last time: start over
            self.index = 0
        self._progress = mp.Queue()
        self._process = mp.Process(
            target=_speaker_process,
            args=([c.text for c in self.chunks], self.index, self.speed, self.backend, self._progress),
            daemon=True,  # dies with the app
        )
        self._process.start()

    def pause(self) -> None:
        """Stop talking but keep our place (the current sentence restarts on resume)."""
        self._kill()

    def stop(self) -> None:
        self._kill()
        self.index = 0

    def set_speed(self, speed: float) -> None:
        """Change speed. If we're talking, restart the current sentence at the new speed."""
        self.speed = speed
        if self.is_speaking:
            self.play()

    def chunk_at(self, char_offset: int) -> int:
        """Which sentence contains this character? (for 'read from here')"""
        for i, chunk in enumerate(self.chunks):
            if chunk.end > char_offset:
                return i
        return max(0, len(self.chunks) - 1)

    def poll(self) -> str | None:
        """Read progress messages from the child. Returns 'finished' when done."""
        if self._progress is None:
            return None
        status = None
        try:
            while True:
                kind, value = self._progress.get_nowait()
                self.index = value
                status = kind
        except queue.Empty:
            pass
        if status == "finished":
            self._kill()
        elif self._process is not None and not self._process.is_alive() and self._process.exitcode not in (0, None):
            status = "error"  # e.g. no voices installed
            self._kill()
        return status

    def _kill(self) -> None:
        if self._process is not None:
            if self._process.is_alive():
                self._process.terminate()
            self._process.join(timeout=1)
        self._process = None
        self._progress = None

    def shutdown(self) -> None:
        self._kill()
