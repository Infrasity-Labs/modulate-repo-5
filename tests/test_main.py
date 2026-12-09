import pytest

from call_router.__main__ import load_dotenv


def load(tmp_path, text, monkeypatch, names):
    import os

    for name in names:
        monkeypatch.delenv(name, raising=False)
    path = tmp_path / ".env"
    path.write_text(text)
    load_dotenv(path)
    return {n: os.environ.get(n) for n in names}


def test_dotenv_sets_values_skips_comments_and_strips_quotes(tmp_path, monkeypatch):
    got = load(tmp_path, "# c\n\nA=plain\nB='single'\nC=\"double\"\nnot a setting\nD = spaced \n", monkeypatch, "ABCD")
    assert got == {"A": "plain", "B": "single", "C": "double", "D": "spaced"}


def test_inline_comments_are_not_part_of_the_value(tmp_path, monkeypatch):
    text = "PORT=8080 # the port\nURL=http://x/#anchor\nQ=\"a # b\" # tail\nEMPTY= # nothing\n"
    got = load(tmp_path, text, monkeypatch, ["PORT", "URL", "Q", "EMPTY"])
    assert got == {"PORT": "8080", "URL": "http://x/#anchor", "Q": "a # b", "EMPTY": ""}  # a # with no space before it stays


def test_export_prefix_is_accepted(tmp_path, monkeypatch):
    got = load(tmp_path, "export FOO=bar\nexport   BAZ='q q'\n", monkeypatch, ["FOO", "BAZ"])
    assert got == {"FOO": "bar", "BAZ": "q q"}


def test_real_environment_wins_over_the_file(tmp_path, monkeypatch):
    monkeypatch.setenv("KEEP", "from-env")
    path = tmp_path / ".env"
    path.write_text("KEEP=from-file\n")
    load_dotenv(path)
    import os

    assert os.environ["KEEP"] == "from-env"


def test_missing_file_is_not_an_error(tmp_path):
    load_dotenv(tmp_path / "nope.env")
