"""PyInstaller entry point for the Top Picks desktop app.

Double-clicking the built app runs the desktop window; any arguments
are passed through to `top-picks desktop` (e.g. --input/--out).
"""
import multiprocessing
import sys

from photo_best_pick.cli import main

if __name__ == "__main__":
    # Required for the engine's parallel workers in a frozen bundle.
    multiprocessing.freeze_support()
    raise SystemExit(main(["desktop", *sys.argv[1:]]))
