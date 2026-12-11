"""Presentation in the terminal: colours, and reviews readable as text.

Colours follow the usual conventions: only when the output is a
terminal, never when `NO_COLOR` is set, always when `FORCE_COLOR` is.
The review published on GitHub stays Markdown; `markdown()` only
changes how it is shown here.
"""

import os
import re
import shutil
import sys
import threading
import time
from dataclasses import dataclass

CODES = {
    "bold": "1",
    "dim": "2",
    "italic": "3",
    "underline": "4",
    "red": "31",
    "green": "32",
    "yellow": "33",
    "blue": "34",
    "magenta": "35",
    "cyan": "36",
}

ANSI = re.compile(r"\x1b\[[0-9;]*m")

# Colours of review methods, CI states and review sections.
MODE_COLOURS = {"casual": "green", "deep": "yellow", "ecosystem": "magenta"}
CI_COLOURS = {"passed": "green", "none": "dim", "pending": "yellow", "failed": "red"}
SECTION_COLOURS = {
    "Summary": "bold",
    "Blocking": "red",
    "Non-blocking": "yellow",
    "Architectural questions": "blue",
    "Cross-project recommendations": "magenta",
    "Knowledge proposals": "cyan",
    "Not checked": "dim",
}


def colours_wanted(stream=sys.stdout) -> bool:
    if os.environ.get("NO_COLOR"):
        return False
    if os.environ.get("FORCE_COLOR"):
        return True
    return hasattr(stream, "isatty") and stream.isatty()


def visible_length(text: str) -> int:
    return len(ANSI.sub("", text))


@dataclass
class Style:
    enabled: bool = False
    width: int = 0  # 0: no wrapping

    @classmethod
    def detect(cls) -> "Style":
        """Colours and wrapping for standard output, when it is a terminal."""
        if not sys.stdout.isatty():
            return cls(enabled=colours_wanted())
        columns = shutil.get_terminal_size((100, 24)).columns
        return cls(enabled=colours_wanted(), width=max(40, min(columns, 100)))

    def __call__(self, text: str, *styles: str) -> str:
        """`text` in the given styles, for example style("Error", "bold", "red")."""
        if not self.enabled or not styles or not text:
            return text
        codes = ";".join(CODES[s] for s in styles)
        return f"\x1b[{codes}m{text}\x1b[0m"

    # Common shapes of output.

    def label(self, name: str, value: str, *styles: str) -> str:
        return f"{self(name + ':', 'bold')} {self(value, *styles)}"

    def progress(self, text: str) -> str:
        return self(text, "dim")

    def warning(self, text: str) -> str:
        return self.wrap(f"{self('Warning:', 'bold', 'yellow')} {text}", indent="  ")

    def failure(self, label: str, text: str) -> str:
        return self.wrap(f"{self(label + ':', 'bold', 'red')} {text}", indent="  ")

    def success(self, label: str, text: str) -> str:
        return f"{self(label + ':', 'bold', 'green')} {text}"

    def mode(self, mode: str) -> str:
        return self(mode, "bold", MODE_COLOURS.get(mode, "bold"))

    def ci(self, overall: str) -> str:
        return self(overall, CI_COLOURS.get(overall.lower(), "bold"))

    def command(self, command: str) -> str:
        return f"{self('$', 'dim')} {self(command, 'cyan')}"

    # Text.

    def wrap(self, text: str, indent: str = "", first: str = "") -> str:
        """Wrap at word boundaries, counting only visible characters.

        `first` starts the first line, `indent` the next ones."""
        if not self.width:
            return first + text
        lines, line, length = [], first, visible_length(first)
        start = length
        for word in text.split(" "):
            size = visible_length(word)
            if length > start and length + 1 + size > self.width:
                lines.append(line)
                line, length = indent + word, len(indent) + size
                start = len(indent)
            else:
                separator = " " if length > start else ""
                line, length = line + separator + word, length + len(separator) + size
        lines.append(line)
        return "\n".join(lines)

    def inline(self, text: str) -> str:
        """Markdown emphasis, code and links, as terminal styles.

        Each word is styled on its own, so that wrapping never splits a
        style."""

        def each_word(styles: tuple[str, ...]):
            return lambda m: " ".join(self(w, *styles) for w in m.group(1).split(" "))

        text = re.sub(r"\[([^\]]+)\]\([^)]+\)", lambda m: m.group(1).replace("`", ""), text)
        text = re.sub(r"`([^`]+)`", each_word(("cyan",)), text)
        text = re.sub(r"\*\*([^*]+)\*\*", each_word(("bold",)), text)
        text = re.sub(r"\*([^*]+)\*", each_word(("italic", "dim")), text)
        return text

    def markdown(self, text: str) -> str:
        """A review, as the reviewer writes it for GitHub, readable in a terminal."""
        out: list[str] = []
        for line in text.splitlines():
            if line.startswith("## "):
                out.append(self(line[3:], "bold", "magenta"))
            elif line.startswith("### "):
                heading = line[4:]
                out.append(self(heading, "bold", SECTION_COLOURS.get(heading, "bold")))
            elif re.fullmatch(r"\|[\s|]*\||\|( --- \|)+", line):
                continue  # the header table's empty head and separator
            elif line.startswith("| "):
                cells = [c.strip() for c in line.strip("|").split("|")]
                name, value = cells[0], " | ".join(cells[1:])
                out.append(self.wrap(self.inline(value), indent=" " * 15, first=self(f"  {name:<12} ", "dim")))
            elif m := re.match(r"(\d+\. |- )(.*)", line):
                marker = m.group(1)
                out.append(self.wrap(self.inline(m.group(2)), indent=" " * len(marker), first=self(marker, "dim")))
            elif m := re.match(r"( +)(.*)", line):
                out.append(self.wrap(self.inline(m.group(2)), indent=m.group(1), first=m.group(1)))
            else:
                out.append(self.wrap(self.inline(line)))
        return "\n".join(out)


def _commands(count: int) -> str:
    return f"{count} command" + ("" if count == 1 else "s")


def duration(seconds: float) -> str:
    minutes, seconds = divmod(int(seconds), 60)
    return f"{minutes}m{seconds:02d}s" if minutes else f"{seconds}s"


class Progress:
    """A session's progress, as it runs.

    The reviewer's narration is printed as lines. In a terminal, one status line,
    updated in place every second, shows the elapsed time, the number of
    commands and the current one. Give it to a provider as
    `Session.progress`, and call `finish()` when the session ends.
    """

    def __init__(
        self,
        style: Style,
        out,
        live: bool,
        narrate: bool = True,
        name: str = "Reviewer",
        stream=sys.stderr,
        clock=time.monotonic,
    ):
        self.style, self.out, self.live, self.stream, self.clock = style, out, live, stream, clock
        self.narrate, self.name = narrate, name
        self.started = clock()
        self.commands = self.failed = 0
        self.current = ""
        self.lock = threading.Lock()
        self.done = threading.Event()
        if live:
            threading.Thread(target=self._tick, daemon=True).start()

    def __call__(self, event) -> None:
        with self.lock:
            # The last message is the review itself, as JSON: not narration.
            if event.kind == "message" and event.text and self.narrate and event.text[0] not in "{[":
                self._clear()
                first = self.style(f"{self.name}: ", "magenta")
                self.out(self.style.wrap(self.style.inline(event.text), indent="  ", first=first))
            elif event.kind == "command":
                self.commands += 1
                self.current = event.text.splitlines()[0] if event.text else ""
            elif event.kind == "command_done" and event.exit_code not in (0, None):
                self.failed += 1
            self._draw()

    def status(self) -> str:
        failed = f", {self.failed} failed" if self.failed else ""
        text = f"  {duration(self.clock() - self.started)} · {_commands(self.commands)}{failed}"
        if self.current:
            room = (self.style.width or 100) - len(text) - 5
            current = self.current if len(self.current) <= room else self.current[: max(room - 1, 0)] + "…"
            text += f" · {current}"
        return text

    def finish(self) -> str:
        """Stop updating; the summary of the session."""
        self.done.set()
        with self.lock:
            self._clear()
        failed = f", {self.failed} of them failed" if self.failed else ""
        return f"Session finished in {duration(self.clock() - self.started)}: {_commands(self.commands)}{failed}."

    def _tick(self) -> None:
        while not self.done.wait(1):
            with self.lock:
                self._draw()

    def _draw(self) -> None:
        if self.live and not self.done.is_set():
            self.stream.write("\r\x1b[2K" + self.style(self.status(), "dim"))
            self.stream.flush()

    def _clear(self) -> None:
        if self.live:
            self.stream.write("\r\x1b[2K")
            self.stream.flush()
