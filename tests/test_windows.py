"""The Windows calls, on a real Windows desktop. Skipped anywhere else."""
import ctypes
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from ctypes import wintypes
from pathlib import Path

import pytest

from conftest import KEY, tab, tab_list
from pc_watcher import config
from pc_watcher.front import identify
from pc_watcher.receiver import PORT
from pc_watcher.settings import Settings
from pc_watcher.watcher import ASLEEP_SECONDS
from tools.build import build
from tools.fake_assistant import SETTINGS, FakeAssistant

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="needs Windows")
ADDON_KEY = "addon-key"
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


class RunningWatcher:
    """The whole program, set up and started the way you'd do it, reporting to a stand-in assistant."""

    def __init__(self, folder):
        self.fake = FakeAssistant(KEY, SETTINGS | {"poll_seconds": 1, "report_seconds": 5})
        self.folder = folder / "pc-watcher"
        self.environment = os.environ | {"LOCALAPPDATA": str(folder)}
        config.save(config.Config(self.fake.url, KEY, ADDON_KEY), self.folder / "config.toml")
        pythonw = Path(sys.executable).with_name("pythonw.exe")
        self.process = subprocess.Popen([pythonw, "-m", "pc_watcher"], cwd=PROJECT, env=self.environment)

    def command(self, *arguments):
        return subprocess.run([sys.executable, "-m", "pc_watcher", *arguments], cwd=PROJECT, env=self.environment,
                              capture_output=True, text=True, timeout=30)

    def usage(self):
        """Memory in bytes, open handles and processor seconds, as Windows counts them."""
        script = f"$p = Get-Process -Id {self.process.pid}; $p.PrivateMemorySize64, $p.HandleCount, $p.CPU"
        out = subprocess.run(["powershell", "-NoProfile", "-Command", script], capture_output=True, text=True, check=True)
        memory, handles, processor = out.stdout.split()
        return int(memory), int(handles), float(processor)

    def close(self):
        self.process.kill()
        self.process.wait()
        self.fake.close()


@pytest.fixture
def running(tmp_path):
    watcher = RunningWatcher(tmp_path)
    try:
        eventually(lambda: watcher.fake.reports)
        yield watcher
    finally:
        watcher.close()


def test_the_whole_watcher_reports_a_game_then_stops_when_told(running, open_window):
    open_window(r"steamapps\common\Fake Game\fakegame.exe", "Fake Game")
    eventually(lambda: any(r["front"]["name"] == "Fake Game" for r in running.fake.reports))
    second = running.command()
    assert second.returncode == 3 and "already running" in second.stderr
    stop = running.command("stop")
    assert stop.returncode == 0, stop.stdout
    assert running.process.wait(10) == 0
    assert running.fake.reports[-1]["stopping"] is True


def test_nothing_private_is_left_on_the_disk(running, open_window):
    running.fake.settings |= {"version": 2, "blocked_words": ["participant"]}
    open_window("notes.exe", "Participant 14, Sam Lee")
    eventually(lambda: running.fake.reports[-1]["front"]["kind"] == "blocked")
    open_window("other.exe", "Letter to Sam Lee")
    eventually(lambda: running.fake.reports[-1]["front"]["kind"] == "other")
    running.command("stop")
    for secret in ("Sam Lee", "Participant", "notes", "other.exe"):
        assert secret not in str(running.fake.reports)
    files = {file.name: file.read_text(encoding="utf-8") for file in running.folder.iterdir()}
    assert set(files) == {"config.toml", "watcher.log"}
    log = files["watcher.log"]
    assert KEY not in log and "Sam Lee" not in log and "notes" not in log and "other.exe" not in log


def test_firefox_tabs_reach_the_assistant_as_sites_only(running):
    def send(*tabs, key=ADDON_KEY):
        request = urllib.request.Request(f"http://127.0.0.1:{PORT}/tabs", json.dumps(tab_list(*tabs)).encode(),
                                         {"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
        try:
            return urllib.request.urlopen(request, timeout=5).status
        except urllib.error.HTTPError as e:
            return e.code

    assert send(tab("https://www.youtube.com/watch"), key="wrong") == 401
    assert send(tab("https://www.youtube.com/watch", title="Sam Lee live", audible=True)) == 204
    eventually(lambda: running.fake.reports[-1]["playing"])
    assert running.fake.reports[-1]["playing"][0]["site"] == "youtube.com"
    listening = subprocess.run(["netstat", "-ano", "-p", "TCP"], capture_output=True, text=True).stdout
    mine = [line.split()[1] for line in listening.splitlines()
            if "LISTENING" in line and line.split()[-1] == str(running.process.pid)]
    assert mine == [f"127.0.0.1:{PORT}"]
    assert "Sam" not in str(running.fake.reports)


def test_the_assistant_goes_down_and_comes_back(running, open_window):
    port = running.fake.port
    running.fake.close()
    open_window(r"steamapps\common\Fake Game\fakegame.exe", "Fake Game")
    log = running.folder / "watcher.log"
    eventually(lambda: "no reply from the assistant" in log.read_text())
    time.sleep(3)
    running.fake = FakeAssistant(KEY, running.fake.settings, port)
    eventually(lambda: running.fake.reports)
    assert running.fake.reports[0]["front"]["name"] == "Fake Game"
    assert log.read_text().count("no reply from the assistant") == 1


def test_running_for_a_while_then_sleeping(running, open_window):
    """A minute at 5 times the normal pace, then frozen the way a sleeping PC freezes it."""
    open_window(r"steamapps\common\Fake Game\fakegame.exe", "Fake Game")
    eventually(lambda: running.fake.reports[-1]["front"]["name"] == "Fake Game")
    time.sleep(10)
    memory, handles, processor = running.usage()
    time.sleep(60)
    memory_later, handles_later, processor_later = running.usage()
    print(f"\nmemory {memory} to {memory_later} bytes, handles {handles} to {handles_later}, "
          f"processor {processor_later - processor:.2f} s in 60 s")
    assert memory_later - memory < 3_000_000
    assert handles_later - handles < 20
    assert processor_later - processor < 1.2  # 2% of one core

    started = running.fake.reports[-1]["front"]["since"]
    handle = windows.kernel32.OpenProcess(0x0800, False, running.process.pid)  # PROCESS_SUSPEND_RESUME
    nt = ctypes.WinDLL("ntdll")
    assert nt.NtSuspendProcess(wintypes.HANDLE(handle)) == 0
    time.sleep(ASLEEP_SECONDS + 5)
    before = len(running.fake.reports)
    assert nt.NtResumeProcess(wintypes.HANDLE(handle)) == 0
    windows.CloseHandle(handle)
    woke = eventually(lambda: [r for r in running.fake.reports[before:] if r["front"]["since"] > started])[0]
    assert woke["front"]["since"] == woke["sent_at"]


def test_looking_many_times_leaves_nothing_open():
    count = wintypes.DWORD()

    def handles():
        windows.kernel32.GetProcessHandleCount(wintypes.HANDLE(-1), ctypes.byref(count))
        return count.value

    desktop = windows.Desktop()
    desktop.window_in_front()
    before = handles()
    for _ in range(20_000):  # more than a day
        if window := desktop.window_in_front():
            window.read_title()
        desktop.idle_seconds()
    assert handles() - before < 10


def test_other_accounts_cannot_read_the_key():
    """In the real folder, because that's where Windows sets who can read what."""
    path = config.folder().with_name("pc-watcher-test") / "config.toml"
    try:
        config.save(config.Config("http://127.0.0.1:8420", KEY), path)

        def mentions(group):
            return "SID Found" in subprocess.run(["icacls", path, "/findsid", group], capture_output=True, text=True).stdout

        assert mentions("*S-1-5-18")          # Windows itself, so the check does find things
        assert not mentions("*S-1-1-0")       # everyone
        assert not mentions("*S-1-5-32-545")  # all users
        assert not mentions("*S-1-5-11")      # anyone signed in
    finally:
        shutil.rmtree(path.parent)


def test_windows_shutting_down_gets_a_last_report(running):
    window = windows.FindWindowW(windows.WINDOW_CLASS, None)
    windows.PostMessageW(window, windows.WM_ENDSESSION, 0, 0)  # called off: keep going
    time.sleep(1)
    assert running.process.poll() is None and not running.fake.reports[-1]["stopping"]
    windows.PostMessageW(window, windows.WM_ENDSESSION, 1, 0)
    eventually(lambda: running.fake.reports[-1]["stopping"])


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


def watcher_process():
    process = wintypes.DWORD()
    window = windows.FindWindowW(windows.WINDOW_CLASS, None)
    windows.GetWindowThreadProcessId(window, ctypes.byref(process))
    return process.value if window else None


@pytest.fixture
def installed(tmp_path):
    """Set up and installed the way the README says, in a user folder of its own with an odd name."""
    class Installed:
        user = tmp_path / "J\u00f3 & co 100% (x)"
        home = user / "pc-watcher"
        startup = user / "Microsoft/Windows/Start Menu/Programs/Startup"
        environment = os.environ | {"APPDATA": str(user), "LOCALAPPDATA": str(user)}
        fake = FakeAssistant(KEY, SETTINGS | {"poll_seconds": 1, "report_seconds": 5})

        def command(self, *arguments, file=None):
            return subprocess.run([sys.executable, *(["-I", file] if file else ["-m", "pc_watcher"]), *arguments],
                                  cwd=PROJECT, env=self.environment, capture_output=True, text=True, timeout=30)

        def sign_in(self):
            # Written the way Windows itself starts such a file, which copes with any name.
            subprocess.run(f'cmd /c ""{self.startup / "pc-watcher.cmd"}""', env=self.environment, check=True, timeout=30)

        def log(self, name):
            file = self.home / name
            return file.read_text(encoding="utf-8") if file.exists() else ""

    pc = Installed()
    pc.startup.mkdir(parents=True)
    config.save(config.Config(pc.fake.url, KEY), pc.home / "config.toml")
    on = pc.command("autostart", "on")
    assert on.returncode == 0, on.stderr
    yield pc
    (pc.home / "stop").touch()
    windows.stop_running()
    time.sleep(1.5)   # for a starter between two tries to see that file
    pc.fake.close()


def test_signing_in_starts_it_and_it_comes_back_when_it_breaks(installed):
    installed.sign_in()
    eventually(lambda: installed.fake.reports)
    assert "started version 0" in installed.log("watcher.log")
    refused = installed.command("autostart", "on")
    assert refused.returncode == 1 and "Stop it first" in refused.stderr
    first = watcher_process()
    subprocess.run(["taskkill", "/f", "/pid", str(first)], check=True, capture_output=True)
    second = eventually(lambda: watcher_process(), 30)
    assert second != first
    eventually(lambda: len({report["run_id"] for report in installed.fake.reports}) == 2)
    # Stopped is stopped, also through the installed copy.
    stop = installed.command("stop", file=installed.home / "starter.py")
    assert stop.returncode == 0 and "isn't running now" in stop.stdout
    assert installed.fake.reports[-1]["stopping"] is True
    time.sleep(13)
    assert not windows.is_running()
    assert installed.command("autostart", "on").returncode == 0   # over the old one
    installed.command("autostart", "off")
    installed.command("autostart", "off")
    assert not list(installed.startup.iterdir())


def test_it_updates_itself_but_not_during_a_game(installed, open_window, tmp_path):
    # The same code, only less patient.
    code = installed.home / "versions" / "0" / "pc_watcher" / "updates.py"
    text = code.read_text()
    faster = text.replace("FIRST, HOURLY, SOONER = 60, 3600, 300", "FIRST, HOURLY, SOONER = 1, 2, 2").replace("QUIET = 600", "QUIET = 3")
    assert faster.count("= 1, 2, 2") == faster.count("QUIET = 3 ") == 1
    code.write_text(faster)
    installed.sign_in()
    open_window(r"steamapps\common\Fake Game\fakegame.exe", "Fake Game")
    eventually(lambda: installed.fake.reports and installed.fake.reports[-1]["front"]["name"] == "Fake Game")
    build(tmp_path / "5.zip", 5, "1a2b3c4d5e" * 4)
    installed.fake.build = (5, (tmp_path / "5.zip").read_bytes())
    eventually(lambda: "version 5 is here" in installed.log("watcher.log"), 40)
    time.sleep(8)
    playing = installed.fake.reports[-1]["run_id"]
    assert installed.fake.reports[0]["run_id"] == playing
    open_window("notes.exe", "Notes")
    eventually(lambda: "started version 5" in installed.log("watcher.log"), 30)
    eventually(lambda: installed.fake.reports[-1]["run_id"] != playing)
    assert [r["run_id"] for r in installed.fake.reports if r["stopping"]] == [playing]
    assert "stopped, to start a newer version" in installed.log("watcher.log") and not installed.log("starter.log")
    assert {folder.name for folder in (installed.home / "versions").iterdir()} == {"0", "5"}
    # It knows its new number, and that it's an installed copy.
    say = installed.command("check", file=installed.home / "starter.py")
    assert say.stdout.strip() == "Version 5 can run here."


def test_a_broken_version_is_left_for_the_one_before(installed):
    broken = installed.home / "versions" / "7" / "pc_watcher"
    broken.mkdir(parents=True)
    (broken / "__main__.py").write_text("raise SystemExit(1)")
    installed.sign_in()
    eventually(lambda: installed.fake.reports, 60)
    assert "going back to version 0" in installed.log("starter.log")
    assert installed.log("starter.json") == '{"bad": [7]}'


def test_without_a_setup_it_says_so_and_ends(installed):
    (installed.home / "config.toml").unlink()
    installed.sign_in()
    eventually(lambda: "config.toml is missing" in installed.log("watcher.log"))
    time.sleep(13)
    assert installed.log("watcher.log").count("config.toml is missing") == 1
