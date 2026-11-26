import pytest


@pytest.fixture(autouse=True)
def isolated_state(tmp_path, monkeypatch):
    """Point every test at a throwaway state dir and clear real credentials."""
    monkeypatch.setenv("OPENFANTASY_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("OPENFANTASY_DB", str(tmp_path / "home" / "test.db"))
    # Keep a developer's real .env out of the test run.
    monkeypatch.setenv("OPENFANTASY_ENV", str(tmp_path / "home" / "test.env"))
    for key in (
        "YAHOO_CLIENT_ID",
        "YAHOO_CLIENT_SECRET",
        "YAHOO_REDIRECT_URI",
        "YAHOO_SCOPE",
    ):
        monkeypatch.delenv(key, raising=False)
    return tmp_path
