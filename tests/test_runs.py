from datetime import UTC, datetime

from rene import runs


def test_runs_in_the_same_second_get_distinct_directories(tmp_path):
    layout = runs.Layout(tmp_path)
    now = datetime(2026, 12, 11, 8, 0, 0, tzinfo=UTC)
    first = layout.new_run("acme", "widget", 7, "abcdef0123", now)
    second = layout.new_run("acme", "widget", 7, "abcdef0123", now)
    assert first.name == "acme-widget-7-abcdef0-20261211T080000Z"
    assert second.name == first.name + "-2"
