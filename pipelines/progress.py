"""Per-study progress lines on stderr, with a key to show or hide each study's abstract."""

from __future__ import annotations

import os
import select
import shutil
import sys
import textwrap
import threading
from typing import Self

TOGGLE_KEY = "d"
DETAIL_LINES = 4

_COLOURS = {"relevant": "32", "irrelevant": "31", "skipped": "33"}


class Progress:
    """Print one line per finished study: count, outcome and title.

    With details on, the abstract (trimmed) and the model's reason follow on indented
    lines. When stdin is a terminal, pressing d turns details on or off mid-run.
    """

    def __init__(self, step: str, total: int, details: bool = False) -> None:
        self.step = step
        self.total = total
        self.details = details
        self.done = 0
        self._out = sys.stderr
        self._colour = self._out.isatty()
        self._stop = threading.Event()
        self._saved_tty = None
        self._lock = threading.Lock()

    def __enter__(self) -> Self:
        if self.total and sys.stdin.isatty():
            import termios
            import tty

            fd = sys.stdin.fileno()
            self._saved_tty = termios.tcgetattr(fd)
            tty.setcbreak(fd)  # single key presses, no echo; Ctrl-C still works
            threading.Thread(target=self._read_keys, args=(fd,), daemon=True).start()
            self._write(self._dim(f"{self.step}: {self.total} studies. "
                                  f"Press {TOGGLE_KEY} to show or hide abstracts."))
        return self

    def __exit__(self, *exc) -> None:
        self._stop.set()
        if self._saved_tty is not None:
            import termios

            termios.tcsetattr(sys.stdin.fileno(), termios.TCSADRAIN, self._saved_tty)

    def report(self, outcome: str, title: str, abstract: str | None = None,
               reason: str | None = None) -> None:
        self.done += 1
        width = len(str(self.total))
        label = self._paint(f"{outcome:<10}", _COLOURS.get(outcome))
        lines = [f"[{self.done:>{width}}/{self.total}] {label} {title}"]
        if self.details:
            indent = " " * (width * 2 + 4)
            wrap = max(40, shutil.get_terminal_size().columns - len(indent))
            if abstract:
                body = textwrap.wrap(" ".join(abstract.split()), wrap)
                if len(body) > DETAIL_LINES:
                    body = body[:DETAIL_LINES]
                    body[-1] += " …"
                lines += [self._dim(indent + line) for line in body]
            if reason:
                lines += [self._dim(indent + line)
                          for line in textwrap.wrap(f"Why: {reason}", wrap)]
        self._write("\n".join(lines))

    def _read_keys(self, fd: int) -> None:
        while not self._stop.is_set():
            ready, _, _ = select.select([fd], [], [], 0.2)
            if not ready or self._stop.is_set():
                continue
            key = os.read(fd, 1).decode(errors="ignore").lower()
            if key == TOGGLE_KEY:
                self.details = not self.details
                self._write(self._dim(f"abstracts {'on' if self.details else 'off'}"))

    def _write(self, text: str) -> None:
        with self._lock:
            print(text, file=self._out, flush=True)

    def _paint(self, text: str, code: str | None) -> str:
        return f"\033[{code}m{text}\033[0m" if self._colour and code else text

    def _dim(self, text: str) -> str:
        return self._paint(text, "2")
