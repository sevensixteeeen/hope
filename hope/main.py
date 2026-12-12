"""
main.py - the entry point.

`python run_hope.py some.pdf` (or "Open with > Hope" in Windows Explorer)
opens Hope with that file already loaded.
"""

import multiprocessing
import sys


def main() -> None:
    # Needed so read-aloud (which runs in a separate process) also works in
    # the packaged Hope.exe built with PyInstaller. Harmless otherwise.
    multiprocessing.freeze_support()

    from .app import run  # imported after freeze_support on purpose

    initial_file = sys.argv[1] if len(sys.argv) > 1 else None
    run(initial_file)
