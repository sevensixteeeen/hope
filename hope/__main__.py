"""Lets you start Hope with:  python -m hope [optional file]"""

from .main import main

# The guard matters: read-aloud starts a helper process, which re-imports this
# module on Windows. Without it, every helper would open another window.
if __name__ == "__main__":
    main()
