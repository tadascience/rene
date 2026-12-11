from rene import terminal
from rene.terminal import Style, visible_length

REVIEW = """## Review by René

René is an AI agent ([who René is](https://example.org/rene)).

| | |
| --- | --- |
| Method | casual (chosen by René) |
| Commit | [`0551f4d`](https://example.org/commit) |

### Blocking

1. **Session changes can bypass deep review** (`.github/review.toml:10`), confirmed.
   A PR that changes only `src/xsession.cpp` matches no critical path.
   *Evidence:* the map covers the header only.

### Not checked

- Builds were not run.
"""


def test_plain_style_changes_nothing():
    s = Style()
    assert s("text", "bold", "red") == "text"
    assert s.label("CI", "passed", "green") == "CI: passed"
    assert s.warning("careful") == "Warning: careful"
    assert s.wrap("a " * 200) == "a " * 200  # no wrapping outside a terminal


def test_colours():
    s = Style(enabled=True)
    assert s("x", "bold", "red") == "\x1b[1;31mx\x1b[0m"
    assert s.ci("failed") == "\x1b[31mfailed\x1b[0m"
    assert s.mode("deep") == "\x1b[1;33mdeep\x1b[0m"


def test_colours_wanted(monkeypatch):
    class Tty:
        def isatty(self):
            return True

    monkeypatch.delenv("FORCE_COLOR", raising=False)
    monkeypatch.delenv("NO_COLOR", raising=False)
    assert terminal.colours_wanted(Tty())
    assert not terminal.colours_wanted(object())
    monkeypatch.setenv("FORCE_COLOR", "1")
    assert terminal.colours_wanted(object())
    monkeypatch.setenv("NO_COLOR", "1")
    assert not terminal.colours_wanted(Tty())


def test_wrap_counts_visible_characters():
    s = Style(enabled=True, width=20)
    text = " ".join(s(w, "bold") for w in "one two three four five six seven".split())
    lines = s.wrap(text, indent="  ").splitlines()
    assert len(lines) > 1
    assert all(visible_length(line) <= 20 for line in lines)
    assert all(line.startswith("  ") for line in lines[1:])


def test_markdown_as_text():
    shown = Style(width=60).markdown(REVIEW)
    lines = shown.splitlines()
    assert lines[0] == "Review by René"
    assert "Blocking" in lines and "Not checked" in lines
    assert "(https://" not in shown and "**" not in shown and "`" not in shown
    assert "| --- |" not in shown
    assert "  Method       casual (chosen by René)" in lines
    assert "  Commit       0551f4d" in lines
    assert all(len(line) <= 60 for line in lines)
    # Continuation lines of a finding keep its indentation.
    assert any(line.startswith("   A PR that changes only src/xsession.cpp") for line in lines)


def test_markdown_styles_are_per_word():
    s = Style(enabled=True, width=40)
    shown = s.markdown("**a bold title that is long enough to wrap around the line**")
    for line in shown.splitlines():
        assert line.count("\x1b[1m") == line.count("\x1b[0m")


def test_progress_narrates_counts_and_summarises():
    import io

    from rene.providers import Event

    now = [100.0]
    out: list[str] = []
    stream = io.StringIO()
    progress = terminal.Progress(Style(width=80), out.append, live=True, name="René", stream=stream, clock=lambda: now[0])
    progress(Event("message", "Reading the diff."))
    progress(Event("message", '{"summary": "the review itself"}'))
    progress(Event("command", "rg --files context"))
    progress(Event("command_done", "rg --files context", 0))
    progress(Event("command", "pixi run test\nsecond line"))
    progress(Event("command_done", "pixi run test", 1))
    now[0] = 225.0
    assert progress.status() == "  2m05s · 2 commands, 1 failed · pixi run test"
    assert "\r\x1b[2K" in stream.getvalue()
    assert out == ["René: Reading the diff."]
    assert progress.finish() == "Session finished in 2m05s: 2 commands, 1 of them failed."


def test_progress_outside_a_terminal_writes_no_status():
    import io

    from rene.providers import Event

    stream = io.StringIO()
    progress = terminal.Progress(Style(), [].append, live=False, narrate=False, stream=stream)
    progress(Event("message", "hidden"))
    progress(Event("command", "ls"))
    assert progress.finish() == "Session finished in 0s: 1 command."
    assert stream.getvalue() == ""
