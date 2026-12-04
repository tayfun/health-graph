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

# Fold marks, as in a code editor: folded, unfolded, and the guide beside an unfolded body.
_MARKS = ("▸", "▾", "│")
_ASCII_MARKS = (">", "v", "|")


class Progress:
    """Print one line per finished study: count, outcome and title.

    Each line starts with a fold mark. Unfolded, the abstract (trimmed) and the model's
    reason follow beside a guide line. When stdin is a terminal, pressing d folds or
    unfolds them mid-run.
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
        try:
            "".join(_MARKS).encode(self._out.encoding or "ascii")
            self._marks = _MARKS
        except (UnicodeEncodeError, LookupError):
            self._marks = _ASCII_MARKS

    def __enter__(self) -> Self:
        if self.total and sys.stdin.isatty():
            import termios
            import tty

            fd = sys.stdin.fileno()
            self._saved_tty = termios.tcgetattr(fd)
            tty.setcbreak(fd)  # single key presses, no echo; Ctrl-C still works
            threading.Thread(target=self._read_keys, args=(fd,), daemon=True).start()
            self._write(self._dim(f"{self.step}: {self.total} studies. "
                                  f"Press {TOGGLE_KEY} to unfold or fold abstracts."))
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
        folded, unfolded, guide = self._marks
        label = self._paint(f"{outcome:<10}", _COLOURS.get(outcome))
        body: list[str] = []
        if self.details:
            pad = " " * (width * 2 + 5)  # puts the body under the outcome label
            wrap = max(40, shutil.get_terminal_size().columns - len(pad) - 1)
            if abstract:
                text = textwrap.wrap(" ".join(abstract.split()), wrap)
                if len(text) > DETAIL_LINES:
                    text = text[:DETAIL_LINES]
                    text[-1] += " …"
                body += text
            if reason:
                body += textwrap.wrap(f"Why: {reason}", wrap)
            body = [self._dim(guide + pad) + self._dim(line) for line in body]
        mark = (unfolded if self.details else folded) if abstract or reason else " "
        head = f"{self._dim(mark)} [{self.done:>{width}}/{self.total}] {label} {title}"
        self._write("\n".join([head, *body]))

    def _read_keys(self, fd: int) -> None:
        while not self._stop.is_set():
            ready, _, _ = select.select([fd], [], [], 0.2)
            if not ready or self._stop.is_set():
                continue
            key = os.read(fd, 1).decode(errors="ignore").lower()
            if key == TOGGLE_KEY:
                self.details = not self.details
                state = "unfolded" if self.details else "folded"
                self._write(self._dim(f"abstracts {state}"))

    def _write(self, text: str) -> None:
        with self._lock:
            print(text, file=self._out, flush=True)

    def _paint(self, text: str, code: str | None) -> str:
        return f"\033[{code}m{text}\033[0m" if self._colour and code else text

    def _dim(self, text: str) -> str:
        return self._paint(text, "2")
