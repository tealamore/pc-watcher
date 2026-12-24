import pytest

from pc_watcher.__main__ import _setup
from pc_watcher.autostart import script
from pc_watcher.config import Config, ConfigError, load, make, save


def write(tmp_path, url="http://127.0.0.1:8420", key="abc-123", encoding="utf-8"):
    path = tmp_path / "config.toml"
    path.write_text(f'assistant_url = "{url}"\nassistant_key = "{key}"\n', encoding=encoding)
    return path


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig"])
def test_reads_the_file_also_as_notepad_saves_it(tmp_path, encoding):
    config = load(write(tmp_path, url="http://127.0.0.1:8420/", key=" abc-123 ", encoding=encoding))
    assert (config.assistant_url, config.assistant_key) == ("http://127.0.0.1:8420", "abc-123")
    assert config.addon_key is None
    assert "abc-123" not in repr(config)


@pytest.mark.parametrize("url", [
    "http://localhost:8420", "http://[::1]:8420", "https://pc.tail1234.ts.net", "https://assistant.example.com/x",
])
def test_addresses_that_keep_the_key_private(tmp_path, url):
    assert load(write(tmp_path, url=url)).assistant_url == url


@pytest.mark.parametrize("url", [
    "http://assistant.example.com", "http://192.168.1.20:8420", "http://pc.tail1234.ts.net:8420",
    "http://100.101.102.103:8420", "http://127.0.0.1:99999", "https://a.example:port", "http://127.0.0.1.example.com",
    "http://evil.example/?x=.ts.net", "ftp://127.0.0.1", "127.0.0.1:8420", "", "http://me:pw@127.0.0.1",
])
def test_addresses_that_would_not(tmp_path, url):
    with pytest.raises(ConfigError):
        load(write(tmp_path, url=url))


def test_missing_file_says_what_to_do(tmp_path):
    with pytest.raises(ConfigError, match="pc_watcher setup"):
        load(tmp_path / "config.toml")


def test_what_is_saved_can_be_read_back(tmp_path):
    config = make({"assistant_url": "https://a.example/x", "assistant_key": 'q"uo\\te#=', "addon_key": "addon-9"})
    assert "addon-9" not in repr(config)
    save(config, tmp_path / "new folder" / "config.toml")
    assert load(tmp_path / "new folder" / "config.toml") == config


@pytest.mark.parametrize("key", ["", "  ", "two words", "k\u00e9y"])
def test_keys_that_cannot_be_sent(tmp_path, key):
    with pytest.raises(ConfigError):
        load(write(tmp_path, key=key))


def test_a_broken_file_does_not_show_the_key(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text("assistant_key = super-secret")
    with pytest.raises(ConfigError) as error:
        load(path)
    assert "super-secret" not in str(error.value) and error.value.__cause__ is None


def test_startup_file_copes_with_odd_folders():
    text = script(r"C:\100% mine\pythonw.exe", "C:\\Users\\J\u00f3 & co\\pc-watcher\\starter.py")
    assert ' "C:\\100%% mine\\pythonw.exe" -I "C:\\Users\\J\u00f3 & co\\pc-watcher\\starter.py"\r\n' in text


def answer(monkeypatch, address="", key=""):
    monkeypatch.setattr("builtins.input", lambda prompt: address)
    monkeypatch.setattr("getpass.getpass", lambda prompt: key)


def test_setup_makes_the_add_ons_key_once_and_keeps_what_you_skip(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    answer(monkeypatch, key="first")
    assert _setup() == 0
    first = load(tmp_path / "pc-watcher" / "config.toml")
    assert first.assistant_key == "first" and len(first.addon_key) > 40
    out = capsys.readouterr().out
    assert first.addon_key in out and "first" not in out
    answer(monkeypatch, address="https://a.example")
    assert _setup() == 0
    second = load(tmp_path / "pc-watcher" / "config.toml")
    assert second == Config("https://a.example", "first", first.addon_key)


def test_setup_saves_nothing_it_would_refuse_later(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    for given in ({}, {"key": "k", "address": "http://somewhere.example"}):
        answer(monkeypatch, **given)
        assert _setup() == 1
    assert not (tmp_path / "pc-watcher").exists()
