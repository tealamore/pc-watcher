"""The Windows calls, on a real Windows desktop. Skipped anywhere else."""
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from conftest import KEY
from pc_watcher.front import identify
from pc_watcher.settings import Settings
from tools.fake_assistant import FakeAssistant

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="needs Windows")
PROJECT = Path(__file__).resolve().parent.parent

if sys.platform == "win32":
    from pc_watcher import windows

FORM = """
using System; using System.Windows.Forms;
class Program { [STAThread] static void Main(string[] a) {
  var form = new Form { Text = a[0], TopMost = true };
  form.Shown += (s, e) => form.Activate();
  Application.Run(form); } }
"""


@pytest.fixture(scope="session")
def window_program(tmp_path_factory):
    """A tiny real program with one window, built with the compiler that comes with Windows."""
    folder = tmp_path_factory.mktemp("program")
    (folder / "form.cs").write_text(FORM)
    compiler = Path(os.environ["WINDIR"]) / r"Microsoft.NET\Framework64\v4.0.30319\csc.exe"
    subprocess.run([compiler, "/nologo", "/target:winexe", f"/out:{folder / 'form.exe'}", folder / "form.cs"], check=True)
    return folder / "form.exe"


@pytest.fixture
def open_window(window_program, tmp_path):
    """Opens the program from any path, so it can pose as a Steam game."""
    running = []

    def open_(path, title):
        program = tmp_path / path
        program.parent.mkdir(parents=True, exist_ok=True)
        program.write_bytes(window_program.read_bytes())
        running.append(subprocess.Popen([program, title]))
        return program

    yield open_
    for process in running:
        process.kill()
        process.wait()


def eventually(check, seconds=20):
    end = time.monotonic() + seconds
    while not (result := check()):
        assert time.monotonic() < end, "it didn't happen in time"
        time.sleep(0.1)
    return result


def in_front(name):
    window = windows.Desktop().window_in_front()
    return window if window and window.path and window.path.lower().endswith(name) else None


def test_a_real_window_from_a_steam_folder_is_a_game(open_window):
    open_window(r"steamapps\common\Fake Game\fakegame.exe", "Fake Game")
    window = eventually(lambda: in_front("fakegame.exe"))
    front = identify(window, Settings())
    assert (front.kind, front.program, front.name) == ("game", "fakegame.exe", "Fake Game")


def test_a_real_title_is_read_in_full(open_window):
    title = "Caf\u00e9 \u4f60\u597d " + "x" * 600
    open_window("notes.exe", title)
    assert eventually(lambda: in_front("notes.exe")).read_title() == title


def test_idle_time_grows_and_survives_the_clock_starting_again(monkeypatch):
    desktop = windows.Desktop()
    before = desktop.idle_seconds()
    time.sleep(2.2)
    assert before + 1 <= desktop.idle_seconds() <= before + 4

    def last_input(pointer):
        pointer._obj.dwTime = 0xFFFFFFFF - 1999
        return True
    monkeypatch.setattr(windows, "GetLastInputInfo", last_input)
    monkeypatch.setattr(windows, "GetTickCount", lambda: 3000)
    assert desktop.idle_seconds() == 5


def test_a_program_that_is_gone_or_protected_has_no_path():
    gone = subprocess.Popen([sys.executable, "-c", ""])
    gone.wait()
    assert windows._program_path(4) is None      # Windows itself
    assert windows._program_path(0) is None


@pytest.fixture
def running_watcher(tmp_path):
    """The whole program, started the way you'd start it, reporting to a stand-in assistant."""
    fake = FakeAssistant(KEY)
    config = PROJECT / "config.toml"
    assert not config.exists(), "this test would overwrite your own config.toml"
    config.write_text(f'assistant_url = "{fake.url}"\nassistant_key = "{KEY}"\n')
    environment = os.environ | {"LOCALAPPDATA": str(tmp_path)}
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    process = subprocess.Popen([pythonw, "-m", "pc_watcher"], cwd=PROJECT, env=environment)
    try:
        eventually(lambda: fake.reports)
        yield fake, process, tmp_path / "pc-watcher" / "watcher.log"
    finally:
        process.kill()
        process.wait()
        config.unlink()
        fake.close()


def test_the_whole_watcher_reports_a_game_then_stops_when_told(running_watcher, open_window):
    fake, process, log = running_watcher
    open_window(r"steamapps\common\Fake Game\fakegame.exe", "Fake Game")
    eventually(lambda: any(r["front"]["name"] == "Fake Game" for r in fake.reports))
    second = subprocess.run([sys.executable, "-m", "pc_watcher"], cwd=PROJECT, capture_output=True, text=True)
    assert second.returncode == 1 and "already running" in second.stderr
    stop = subprocess.run([sys.executable, "-m", "pc_watcher", "stop"], cwd=PROJECT, capture_output=True, text=True)
    assert stop.returncode == 0, stop.stdout
    assert process.wait(10) == 0
    assert fake.reports[-1]["stopping"] is True
    assert "Fake Game" not in log.read_text() and "fakegame" not in log.read_text()


def test_windows_shutting_down_gets_a_last_report(running_watcher):
    fake, process, _ = running_watcher
    window = windows.FindWindowW(windows.WINDOW_CLASS, None)
    windows.PostMessageW(window, windows.WM_ENDSESSION, 0, 0)  # called off: keep going
    time.sleep(1)
    assert process.poll() is None and not fake.reports[-1]["stopping"]
    windows.PostMessageW(window, windows.WM_ENDSESSION, 1, 0)
    eventually(lambda: fake.reports[-1]["stopping"])


def test_show_prints_reports_and_sends_nothing(open_window):
    open_window(r"steamapps\common\Fake Game\fakegame.exe", "Fake Game")
    eventually(lambda: in_front("fakegame.exe"))
    process = subprocess.Popen([sys.executable, "-m", "pc_watcher", "show"], cwd=PROJECT, stdout=subprocess.PIPE, text=True)
    lines = []
    reader = threading.Thread(target=lambda: lines.extend(process.stdout))
    reader.start()
    eventually(windows.is_running)
    time.sleep(2)
    assert windows.stop_running()
    assert process.wait(10) == 0
    reader.join(5)
    text = "".join(lines)
    first = json.JSONDecoder().raw_decode(text[text.index("{"):])[0]
    assert first["front"]["name"] == "Fake Game"


def test_autostart_file_starts_the_watcher(tmp_path):
    startup = tmp_path / "Microsoft/Windows/Start Menu/Programs/Startup"
    startup.mkdir(parents=True)
    environment = os.environ | {"APPDATA": str(tmp_path), "LOCALAPPDATA": str(tmp_path)}

    def autostart(when):
        subprocess.run([sys.executable, "-m", "pc_watcher", "autostart", when], cwd=PROJECT, env=environment, check=True)

    autostart("on")
    subprocess.run(["cmd", "/c", startup / "pc-watcher.cmd"], env=environment, check=True, timeout=30)
    # There is no config.toml here, so it starts, says so in the log, and stops.
    log = tmp_path / "pc-watcher" / "watcher.log"
    eventually(lambda: log.exists() and "config.toml is missing" in log.read_text())
    autostart("off")
    autostart("off")
    assert not list(startup.iterdir())
