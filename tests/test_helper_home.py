"""The helper's directory, and the one-time copy of an `.env` left under the old name."""

from yuanji_computer_use.helper import home


def test_an_old_env_is_copied_once_and_an_existing_one_is_kept(tmp_path, monkeypatch):
    old = tmp_path / "old"
    old.mkdir()
    (old / ".env").write_text("TYPESAFE_API_KEY=secret\n", encoding="utf-8")
    new = tmp_path / "new"
    monkeypatch.setenv("YUANJI_COMPUTER_USE_HOME", str(new))
    monkeypatch.setattr(home.Home, "legacy_root", staticmethod(lambda: old))
    home.Home.migrate_env()
    assert (new / ".env").read_text(encoding="utf-8") == "TYPESAFE_API_KEY=secret\n"
    assert (old / ".env").read_text(encoding="utf-8") == "TYPESAFE_API_KEY=secret\n"
    (new / ".env").write_text("KEEP=1\n", encoding="utf-8")
    home.Home.migrate_env()
    assert (new / ".env").read_text(encoding="utf-8") == "KEEP=1\n"


def test_jev_home_is_still_a_fallback(tmp_path, monkeypatch):
    monkeypatch.delenv("YUANJI_COMPUTER_USE_HOME", raising=False)
    monkeypatch.setenv("JEV_HOME", str(tmp_path / "legacy-override"))
    assert home.Home.root() == tmp_path / "legacy-override"
    monkeypatch.setenv("YUANJI_COMPUTER_USE_HOME", str(tmp_path / "new"))
    assert home.Home.root() == tmp_path / "new"
