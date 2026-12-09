from call_router.__main__ import load_dotenv


def test_dotenv_sets_values_skips_comments_and_strips_quotes(tmp_path, monkeypatch):
    for name in ("A", "B", "C", "D"):
        monkeypatch.delenv(name, raising=False)
    path = tmp_path / ".env"
    path.write_text("# comment\n\nA=plain\nB='single'\nC=\"double\"\nnot a setting\nD = spaced \n")
    load_dotenv(path)
    import os

    assert (os.environ["A"], os.environ["B"], os.environ["C"], os.environ["D"]) == ("plain", "single", "double", "spaced")


def test_real_environment_wins_over_the_file(tmp_path, monkeypatch):
    monkeypatch.setenv("KEEP", "from-env")
    path = tmp_path / ".env"
    path.write_text("KEEP=from-file\n")
    load_dotenv(path)
    import os

    assert os.environ["KEEP"] == "from-env"


def test_missing_file_is_not_an_error(tmp_path):
    load_dotenv(tmp_path / "nope.env")
