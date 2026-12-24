import json
import logging
import shutil
import socket
import ssl
import subprocess
import threading
import time as clock
import tracemalloc
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from conftest import KEY, FakeDesktop
from pc_watcher.assistant import Assistant, Unreachable
from pc_watcher.settings import Settings
from pc_watcher.watcher import ASK_AGAIN_SECONDS, Watcher
from tools.fake_assistant import SETTINGS, FakeAssistant

GAME = r"C:\Steam\steamapps\common\Hades\Hades.exe"
WORD = r"C:\Office\WINWORD.EXE"


@pytest.fixture
def watcher(desktop, time, assistant):
    return make(desktop, time, assistant.url)


def make(desktop, time, url, key=KEY):
    return Watcher(desktop, Assistant(url, key), now=lambda: time.now, monotonic=lambda: time.ticks)


def kinds(assistant):
    return [report["front"]["kind"] for report in assistant.reports]


def test_starting_a_game_is_reported_at_once_and_keeps_its_start(watcher, desktop, time, assistant):
    desktop.show(WORD)
    watcher.step()
    time.pass_(5)
    desktop.show(GAME)
    desktop.idle = 3
    watcher.step()
    time.pass_(30)
    watcher.step()
    first, second = assistant.reports[1:]
    assert first["front"] == {"kind": "game", "program": "Hades.exe", "name": "Hades", "site": None,
                              "since": "2026-12-24T00:10:05Z"}
    assert first["idle_seconds"] == 3 and first["playing"] == [] and first["stopping"] is False
    assert second["front"] == first["front"]
    assert [r["seq"] for r in assistant.reports] == [1, 2, 3]


def test_nothing_new_is_reported_every_30_seconds_only(watcher, desktop, time, assistant):
    desktop.show(WORD)
    for _ in range(13):  # one minute, looking every 5 seconds
        desktop.idle += 5
        watcher.step()
        time.pass_(5)
    assert len(assistant.reports) == 3


def test_nothing_is_reported_before_the_block_list_is_known(watcher, desktop, time, assistant):
    desktop.show(WORD)
    assistant.answer_with["/v1/watcher/settings"] = 503
    for _ in range(3):
        watcher.step()
        time.pass_(5)
    watcher.say_goodbye()
    assert not any("/v1/state" in call for call in assistant.calls)
    assistant.answer_with.clear()
    watcher.step()
    assert kinds(assistant) == ["other"]


def test_broken_settings_never_replace_the_block_list(watcher, desktop, time, assistant):
    assistant.settings["blocked_programs"] = ["winword"]
    desktop.show(WORD)
    watcher.step()
    assistant.settings = SETTINGS | {"version": 2, "blocked_programs": None}
    for _ in range(4):
        time.pass_(30)
        watcher.step()
    assert set(kinds(assistant)) == {"blocked"}


def test_a_mistyped_block_list_is_explained_without_repeating_it(watcher, desktop, time, assistant, caplog):
    assistant.settings["blocked_sites"] = ["mybank.com, chase.com"]
    desktop.show(GAME)
    for _ in range(13):
        watcher.step()
        time.pass_(5)
    assert assistant.reports == [] and assistant.calls.count("GET /v1/watcher/settings") == 3
    assert "nothing is reported until that's fixed: entry 1 of blocked_sites must be one site" in caplog.text
    assert "mybank" not in caplog.text and "chase" not in caplog.text
    assistant.settings["blocked_sites"] = ["mybank.com", "chase.com"]
    time.pass_(30)
    watcher.step()
    assert kinds(assistant) == ["game"]


def test_a_new_block_list_applies_at_the_next_look(watcher, desktop, time, assistant):
    desktop.show(WORD)
    watcher.step()
    assistant.settings |= {"version": 2, "blocked_programs": ["winword"]}
    time.pass_(30)
    watcher.step()   # hears that there are newer settings
    time.pass_(5)
    watcher.step()
    assert kinds(assistant) == ["other", "other", "blocked"]
    assert assistant.reports[-1]["front"]["program"] is None
    assert assistant.calls.count("GET /v1/watcher/settings") == 2


def test_when_the_assistant_comes_back_it_gets_only_the_latest(watcher, desktop, time, assistant):
    desktop.show(WORD)
    watcher.step()
    assistant.answer_with["/v1/state"] = 503
    for path in (GAME, WORD, GAME):
        time.pass_(5)
        desktop.show(path)
        watcher.step()
    assistant.answer_with.clear()
    time.pass_(5)
    watcher.step()
    assert kinds(assistant) == ["other", "game"]
    assert assistant.reports[-1]["front"]["since"] == "2026-12-24T00:10:15Z"


def test_a_refused_report_is_not_sent_again(watcher, desktop, time, assistant):
    desktop.show(WORD)
    watcher.step()
    assistant.answer_with["/v1/state"] = 400
    desktop.show(GAME)
    for _ in range(5):
        time.pass_(5)
        watcher.step()
    assert assistant.calls.count("POST /v1/state") == 2


def test_wrong_key_is_said_once_and_not_hammered(desktop, time, assistant, caplog):
    watcher = make(desktop, time, assistant.url, key="wrong")
    for _ in range(10):
        watcher.step()
        time.pass_(5)
    assert assistant.calls == ["GET /v1/watcher/settings"]
    assert caplog.text.count("check the key") == 1
    assert "wrong" not in caplog.text
    time.pass_(ASK_AGAIN_SECONDS)
    watcher.step()
    assert len(assistant.calls) == 2


def test_no_assistant_at_all(desktop, time, caplog):
    with socket.socket() as taken:   # a port nothing answers on
        taken.bind(("127.0.0.1", 0))
        watcher = make(desktop, time, f"http://127.0.0.1:{taken.getsockname()[1]}")
        for _ in range(5):
            watcher.step()
    assert caplog.text.count("no reply from the assistant") == 1


def test_a_redirect_is_not_followed_with_the_key(desktop, time, assistant):
    elsewhere = FakeAssistant(KEY)
    class Redirect(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(302)
            self.send_header("Location", elsewhere.url + self.path)
            self.end_headers()

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Redirect)
    threading.Thread(target=server.handle_request, daemon=True).start()
    make(desktop, time, f"http://127.0.0.1:{server.server_port}").step()
    server.server_close()
    elsewhere.close()
    assert elsewhere.calls == []


OK = b"HTTP/1.1 200 OK\r\n"


@pytest.fixture(scope="module")
def certificate(tmp_path_factory):
    """One made up for these tests. It's good for this PC only, and gone afterwards."""
    if not shutil.which("openssl"):
        pytest.skip("needs openssl to make a certificate")
    folder = tmp_path_factory.mktemp("tls")
    (folder / "how").write_text("[req]\ndistinguished_name=n\nx509_extensions=e\n[n]\n[e]\nsubjectAltName=IP:127.0.0.1\n")
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-subj", "/CN=test", "-config",
                    folder / "how", "-keyout", folder / "key", "-out", folder / "certificate"], check=True, capture_output=True)
    return folder


def dripping(start, tls=None):
    """An assistant that says `start`, and then one byte every tenth of a second. Returns its port."""
    server = socket.create_server(("127.0.0.1", 0))

    def drip():
        with server:
            connection, _ = server.accept()
        try:
            if tls:
                connection = tls.wrap_socket(connection, server_side=True)
            connection.sendall(start)
            while True:
                connection.sendall(b" ")
                clock.sleep(0.1)
        except OSError:
            connection.close()

    threading.Thread(target=drip, daemon=True).start()
    return server.getsockname()[1]


def assert_cut_off(address):
    started = clock.monotonic()
    with pytest.raises(Unreachable):
        Assistant(address, KEY).send({}, timeout=0.5)
    assert clock.monotonic() - started < 2


@pytest.mark.parametrize("secure", [False, True], ids=["http", "https"])
@pytest.mark.parametrize("start", [
    OK + b"Content-Length: 9999\r\n\r\n", OK + b"Connection: close\r\n\r\n", OK + b"Connection: close\r\nContent-Length: 9999\r\n\r\n",
    b"HTTP/1.0 200 OK\r\n\r\n", b"HTTP/1.1 500 Oh\r\nConnection: close\r\n\r\n", OK + b"X: ", b"",
], ids=["body", "body until it closes", "both", "old", "error", "headers", "at once"])
def test_a_reply_that_drips_in_is_cut_off(start, secure, request, monkeypatch):
    if not secure:
        return assert_cut_off(f"http://127.0.0.1:{dripping(start)}")
    folder = request.getfixturevalue("certificate")
    server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server.load_cert_chain(folder / "certificate", folder / "key")
    trusting = ssl.create_default_context(cafile=folder / "certificate")
    monkeypatch.setattr(ssl, "create_default_context", lambda: trusting)
    assert_cut_off(f"https://127.0.0.1:{dripping(start, server)}")


def test_a_handshake_that_drips_in_is_cut_off():
    # The start of a long https message, so that the rest is waited for.
    assert_cut_off(f"https://127.0.0.1:{dripping(b'\x16\x03\x03\x3f\xff')}")


def test_https_works_and_an_unknown_certificate_gets_nothing(certificate, monkeypatch):
    heard = []

    class Reply(BaseHTTPRequestHandler):
        def do_POST(self):
            heard.append(self.headers["Host"])
            self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"settings_version": 7}')

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Reply)
    server.handle_error = lambda *args: None
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(certificate / "certificate", certificate / "key")
    server.socket = tls.wrap_socket(server.socket, server_side=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    here = Assistant(f"https://127.0.0.1:{server.server_port}", KEY)
    try:
        with pytest.raises(Unreachable, match="SSLCertVerificationError"):
            here.send({})
        assert heard == []
        trusting = ssl.create_default_context(cafile=certificate / "certificate")
        monkeypatch.setattr(ssl, "create_default_context", lambda: trusting)
        assert here.send({}) == 7
        assert heard == [f"127.0.0.1:{server.server_port}"]
    finally:
        server.shutdown()
        server.server_close()


def test_the_address_can_have_a_folder(desktop, time):
    assert make(desktop, time, "https://a.example/x")._assistant._folder == "/x"


def test_sleep_does_not_count_as_playing(watcher, desktop, time, assistant):
    desktop.show(GAME)
    watcher.step()
    time.pass_(8 * 3600)
    watcher.step()
    assert assistant.reports[-1]["front"]["since"] == assistant.reports[-1]["sent_at"]


def test_a_clock_set_back_never_gives_a_start_in_the_future(watcher, desktop, time, assistant):
    desktop.show(GAME)
    watcher.step()
    time.now -= timedelta(hours=1)
    time.ticks += 30
    watcher.step()
    assert assistant.reports[-1]["front"]["since"] <= assistant.reports[-1]["sent_at"]


def test_the_last_report_says_stopping(watcher, desktop, assistant):
    desktop.show(GAME)
    stop = threading.Event()
    thread = threading.Thread(target=watcher.run, args=(stop,))
    thread.start()
    while not assistant.reports:
        pass
    stop.set()
    thread.join(5)
    assert not thread.is_alive()
    assert [r["stopping"] for r in assistant.reports] == [False, True]


def test_an_error_while_looking_does_not_end_the_watching(watcher, desktop, assistant, caplog):
    desktop.window = OSError("C:\\students\\grades.xlsx")
    assistant.settings["poll_seconds"] = 1
    stop = threading.Event()
    thread = threading.Thread(target=watcher.run, args=(stop,))
    thread.start()
    while "unexpected error" not in caplog.text:
        pass
    desktop.show(GAME)
    while not assistant.reports:
        assert thread.is_alive()
    stop.set()
    thread.join(5)
    assert "grades" not in caplog.text


def test_titles_never_leave_and_are_never_logged(watcher, desktop, time, assistant, caplog):
    caplog.set_level(logging.DEBUG)
    assistant.settings["blocked_words"] = ["grades"]
    desktop.show(WORD, "Letter to Sam Lee")
    watcher.step()
    time.pass_(5)
    desktop.show(WORD, "Sam Lee grades")
    watcher.step()
    assert kinds(assistant) == ["other", "blocked"]
    everything = json.dumps(assistant.reports) + caplog.text
    assert "Sam" not in everything and "WINWORD" not in caplog.text


def test_a_day_of_watching_does_not_use_more_and_more_memory(desktop, time):
    class Deaf:
        def send(self, report, timeout=5):
            return 0

    watcher = Watcher(desktop, Deaf(), settings=Settings(), now=lambda: time.now, monotonic=lambda: time.ticks)

    def hours(count):
        for look in range(count * 720):
            desktop.show(GAME if look % 7 else WORD, f"title {look}")
            watcher.step()
            time.pass_(5)

    tracemalloc.start()
    hours(1)
    before = tracemalloc.get_traced_memory()[0]
    hours(24)
    grown = tracemalloc.get_traced_memory()[0] - before
    tracemalloc.stop()
    assert grown < 20_000


def test_two_computers_can_report_at_the_same_time(time, assistant):
    """A PC and a laptop, each with its own count of reports."""
    pc, laptop = FakeDesktop(), FakeDesktop()
    pc.show(GAME)
    laptop.show(WORD)
    watchers = [make(pc, time, assistant.url), make(laptop, time, assistant.url)]
    for _ in range(3):
        for watcher in watchers:
            watcher.step()
        time.pass_(30)
    assert kinds(assistant) == ["game", "other"] * 3 and assistant.ignored == []
    assert len({r["run_id"] for r in assistant.reports}) == 2
