"""Progress on stderr: a line per finished item, with a key to show or hide each
study's abstract, and on a terminal a status bar under them."""

from __future__ import annotations

import os
import select
import shutil
import sys
import textwrap
import threading
import time
from typing import Self

TOGGLE_KEY = "d"
DETAIL_LINES = 4

_COLOURS = {"relevant": "32", "irrelevant": "31", "skipped": "33"}

# Fold marks, as in a code editor: folded, unfolded, and the guide beside an unfolded body.
_MARKS = ("▸", "▾", "│")
_ASCII_MARKS = (">", "v", "|")


BAR_CELLS = 24
# Without a terminal there is no bar, so tick() prints a line this often instead.
TICK_SECONDS = 10


def _duration(seconds: float) -> str:
    if seconds < 90:
        return f"{max(1, round(seconds))} s"
    if seconds < 5400:
        return f"{round(seconds / 60)} min"
    return f"{seconds / 3600:.1f} h"


def took(seconds: float) -> str:
    """An exact time taken, for a summary: 42 s, 3 min 05 s, 1 h 12 min."""
    seconds = round(seconds)
    if seconds < 60:
        return f"{seconds} s"
    if seconds < 3600:
        return f"{seconds // 60} min {seconds % 60:02d} s"
    return f"{seconds // 3600} h {seconds % 3600 // 60:02d} min"


def bar_text(step: str, done: int, total: int, noun: str, elapsed: float,
             columns: int = 80, cells: str = "━─") -> str:
    """The status bar: how far a step is, and roughly how long is left."""
    share = min(1.0, done / total) if total else 1.0
    filled = round(share * BAR_CELLS)
    text = (f"{step} {cells[0] * filled}{cells[1] * (BAR_CELLS - filled)} {share:4.0%}  "
            f"{done:,} of {total:,} {noun}")
    if 0 < done < total and elapsed > 0:
        text += f"  about {_duration(elapsed / done * (total - done))} left"
    return text[:max(10, columns - 1)]


class Progress:
    """Print one line per finished item: count, outcome and title. On a terminal a
    status bar stays on the last line, with the share done and the time left.

    Each line starts with a fold mark. Unfolded, the abstract (trimmed) and the model's
    reason follow beside a guide line. When stdin is a terminal, pressing d folds or
    unfolds them mid-run; foldable=False is for steps with nothing to unfold.
    """

    def __init__(self, step: str, total: int, details: bool = False,
                 noun: str = "studies", foldable: bool = True) -> None:
        self.step = step
        self.total = total
        self.details = details
        self.noun = noun
        self.foldable = foldable
        self.done = 0
        self._out = sys.stderr
        self._colour = self._out.isatty()
        self._bar = self._out.isatty() and total > 0
        self._started = self._ticked = time.monotonic()
        self._stop = threading.Event()
        self._saved_tty = None
        self._lock = threading.Lock()
        try:
            "".join(_MARKS).encode(self._out.encoding or "ascii")
            self._marks, self._cells = _MARKS, "━─"
        except (UnicodeEncodeError, LookupError):
            self._marks, self._cells = _ASCII_MARKS, "#-"

    def __enter__(self) -> Self:
        if self.total and self.foldable and sys.stdin.isatty():
            import termios
            import tty

            fd = sys.stdin.fileno()
            self._saved_tty = termios.tcgetattr(fd)
            tty.setcbreak(fd)  # single key presses, no echo; Ctrl-C still works
            threading.Thread(target=self._read_keys, args=(fd,), daemon=True).start()
            self._write(self._dim(f"{self.step}: {self.total} {self.noun}. "
                                  f"Press {TOGGLE_KEY} to unfold or fold abstracts."))
        else:
            self._write(None)
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def close(self) -> None:
        """Take the status bar off the screen and give the keyboard back."""
        self._exit_keys()
        if self._bar:
            with self._lock:
                self._out.write("\r\033[K")
                self._out.flush()
            self._bar = False

    def tick(self, done: int) -> None:
        """Move the bar to done without printing a line. Without a terminal, print
        a plain line now and then instead."""
        self.done = done
        if self._bar:
            self._write(None)
        elif done >= self.total or time.monotonic() - self._ticked >= TICK_SECONDS:
            self._ticked = time.monotonic()
            self._write(f"{self.step}: {done:,} of {self.total:,} {self.noun}")

    def _exit_keys(self) -> None:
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

    def _write(self, text: str | None) -> None:
        """Print a line (None for none) and, on a terminal, redraw the bar under it."""
        with self._lock:
            if not self._bar:
                if text is not None:
                    print(text, file=self._out, flush=True)
                return
            bar = bar_text(self.step, self.done, self.total, self.noun,
                           time.monotonic() - self._started,
                           shutil.get_terminal_size().columns, self._cells)
            line = "" if text is None else text + "\n"
            self._out.write(f"\r\033[K{line}{bar}")
            self._out.flush()

    def _paint(self, text: str, code: str | None) -> str:
        return f"\033[{code}m{text}\033[0m" if self._colour and code else text

    def _dim(self, text: str) -> str:
        return self._paint(text, "2")
