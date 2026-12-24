import pytest

from pc_watcher.front import BLOCKED, NOTHING, Front, Window, identify, summary
from pc_watcher.settings import Settings, SettingsError, parse
from tools.fake_assistant import SETTINGS

WITCHER = r"D:\SteamLibrary\steamapps\common\The Witcher 3\bin\x64\witcher3.exe"


def settings(**changes):
    return parse(SETTINGS | changes)


def look(path, title="", **changes):
    return identify(Window(path, lambda: title), settings(**changes))


def no_peeking():
    raise AssertionError("the title was read")


def test_steam_game_is_named_after_its_folder():
    assert look(WITCHER) == Front("game", "witcher3.exe", "The Witcher 3")


@pytest.mark.parametrize("path", [
    WITCHER.replace("steamapps", "SteamApps").replace("common", "COMMON"),
    r"\\nas\games\steamapps\common\The Witcher 3\witcher3.exe",
])
def test_steam_folder_in_any_case_and_place(path):
    assert look(path).kind == "game"


@pytest.mark.parametrize("path", [
    r"C:\steamapps\common\loose.exe",                 # no game folder of its own
    r"C:\Program Files (x86)\Steam\steam.exe",
    r"C:\backup\steamapps\common-old\Game\game.exe",
    r"C:\Users\me\notsteamapps\common\Game\game.exe",
])
def test_lookalike_folders_are_not_games(path):
    assert look(path).kind == "other"


@pytest.mark.parametrize("entry", ["RetroArch.exe", "retroarch", r"C:\Emulators\retroarch.exe", " retroarch.exe "])
def test_games_you_list_yourself(entry):
    assert look(r"C:\Emulators\RetroArch.exe", game_programs=[entry]) == Front("game", "RetroArch.exe", "RetroArch")


def test_ignore_list_comes_before_steam():
    path = r"C:\Steam\steamapps\common\wallpaper_engine\wallpaper32.exe"
    assert look(path, ignored_programs=["wallpaper32"]).kind == "other"


@pytest.mark.parametrize("path", [
    r"D:\SteamLibrary\steamapps\common\wallpaper_engine\bin\ui32.exe", r"C:\Steam\steamapps\common\Wallpaper_Engine\wallpaper64.exe",
    r"C:\Steam\steamapps\common\Lossless Scaling\LosslessScaling.exe",
])
def test_well_known_tools_from_steam_are_not_games(path):
    front = look(path)
    assert front.kind == "other" and summary(front, settings()) == Front("other")
    # Your own list has the last word.
    assert look(path, game_programs=[path]).kind == "game"


def test_a_blocked_word_hides_a_tool_from_steam():
    path = r"C:\Steam\steamapps\common\OBS Studio\bin\64bit\obs64.exe"
    assert look(path, "PARTICIPANT 14", blocked_words=["participant"]) == BLOCKED


def test_a_game_with_a_name_like_a_tool_is_a_game():
    assert look(r"C:\Steam\steamapps\common\Blender Bros\game.exe").kind == "game"


def test_block_list_comes_before_everything():
    assert look(WITCHER, blocked_programs=["witcher3"], game_programs=["witcher3"]) == BLOCKED


def test_blocked_word_in_a_title_hides_the_program_too():
    assert look(r"C:\Office\WINWORD.EXE", "PARTICIPANT 14 notes", blocked_words=["participant"]) == BLOCKED


def test_blank_block_list_entries_block_nothing():
    assert look(r"C:\Office\WINWORD.EXE", "notes", blocked_words=["", "  "]).kind == "other"


@pytest.mark.parametrize("path", [WITCHER, r"C:\Program Files\Mozilla Firefox\firefox.exe", r"C:\x\chrome.exe"])
def test_titles_of_games_and_browsers_are_never_read(path):
    assert identify(Window(path, no_peeking), settings(blocked_words=["secret"])).kind in ("game", "browser")


def test_no_title_is_read_when_no_word_is_blocked():
    assert identify(Window(r"C:\x\notes.exe", no_peeking), settings()).kind == "other"


def test_program_windows_refuses_to_name_is_not_a_game():
    front = identify(Window(None, no_peeking), settings(game_programs=["unknown"], blocked_words=["x"]))
    assert front == Front("other")


def test_only_games_and_video_sites_keep_their_names():
    here = settings(video_sites=["youtube.com"])
    game = Front("game", "witcher3.exe", "The Witcher 3")
    assert summary(game, here) == game
    assert summary(Front("browser", "firefox.exe", "firefox", "youtube.com"), here) == Front("browser", site="youtube.com")
    assert summary(Front("browser", "firefox.exe", "firefox", "github.com"), here) == Front("browser")
    assert summary(Front("other", "Signal.exe", "Signal"), here) == Front("other")
    assert summary(BLOCKED, here) == BLOCKED and summary(NOTHING, here) == NOTHING


@pytest.mark.parametrize("field, entry", [
    ("blocked_programs", "signal.exe, slack.exe"), ("blocked_programs", "signal.exe slack.exe"),
    ("blocked_programs", "signal; slack"), ("blocked_programs", "*"), ("blocked_programs", " .EXE"),
    ("blocked_programs", "C:\\Apps\\"),
    ("blocked_programs", "signal.exe/slack.exe"), ("blocked_programs", "signal/slack"), ("blocked_programs", "signal.exe\\slack.exe"),
    ("blocked_programs", "C:\\a\\signal.exe/D:\\b\\slack.exe"), ("game_programs", "a.exe,b.exe"), ("ignored_programs", "what?"),
    ("blocked_words", "thesis\ngrades"),
])
def test_an_entry_that_cannot_work_is_refused_and_not_repeated(field, entry):
    with pytest.raises(SettingsError) as error:
        settings(**{field: ["fine", entry]})
    assert f"entry 2 of {field}" in str(error.value) and entry not in str(error.value)


def test_unusual_program_names_are_fine():
    assert look(r"C:\x\Notes (2) - copy+1.exe", blocked_programs=["Notes (2) - copy+1"]) == BLOCKED
    assert look(r"C:\x\my.app.exe", blocked_programs=["my.app"]) == BLOCKED


def test_nothing_in_front_and_the_lock_screen():
    assert identify(None, settings()) == NOTHING
    assert look(r"C:\Windows\SystemApps\Microsoft.LockApp_cw5n1h2txyewy\LockApp.exe") == NOTHING


def test_defaults_match_the_contract():
    assert parse(SETTINGS | {"version": 0}) == Settings()


@pytest.mark.parametrize("field", SETTINGS)
def test_settings_with_a_missing_field_are_refused(field):
    """Above all the block list: missing must never pass for empty."""
    with pytest.raises(SettingsError):
        parse({name: value for name, value in SETTINGS.items() if name != field})


@pytest.mark.parametrize("change", [
    {"poll_seconds": 0}, {"poll_seconds": -5}, {"poll_seconds": True}, {"poll_seconds": "5"}, {"poll_seconds": 2.5},
    {"report_seconds": 100000}, {"version": None}, {"blocked_words": "bank"}, {"blocked_sites": [None]},
    {"blocked_programs": {"a": 1}},
])
def test_settings_that_make_no_sense_are_refused(change):
    with pytest.raises(SettingsError):
        settings(**change)


@pytest.mark.parametrize("raw", [None, [], "settings", 3])
def test_settings_that_are_not_an_object_are_refused(raw):
    with pytest.raises(SettingsError):
        parse(raw)


def test_fields_from_a_newer_assistant_are_ignored():
    assert settings(something_new=1) == settings()
