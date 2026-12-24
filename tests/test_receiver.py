"""The add-on's port, over real sockets, as an attacker would try it."""
import http.client
import json
import logging
import socket
import threading
import time

import pytest

from conftest import tab, tab_list
from pc_watcher import receiver as module
from pc_watcher.receiver import MAX_BODY, Receiver
from pc_watcher.settings import Settings
from pc_watcher.tabs import Tabs

ADDON_KEY = "addon-key"
LIST = tab_list(tab("https://www.youtube.com/watch", audible=True))


@pytest.fixture
def tabs():
    tabs = Tabs()
    tabs.use(Settings(blocked_sites=("mybank.com",), blocked_words=("participant",)))
    return tabs


@pytest.fixture
def port(tabs):
    receiver = Receiver(ADDON_KEY, tabs, port=0)
    receiver.start()
    while receiver.port is None:
        time.sleep(0.01)
    yield receiver.port
    threading.Thread(target=receiver.close).start()  # it can take half a second


def call(port, method="POST", path="/tabs", body=LIST, **headers):
    sent = {"Authorization": f"Bearer {ADDON_KEY}", "Content-Type": "application/json",
            "Origin": "moz-extension://0b1c", "Host": f"127.0.0.1:{port}"}
    sent |= {name.replace("_", "-"): value for name, value in headers.items()}
    data = body if isinstance(body, (bytes, type(None))) else json.dumps(body).encode()
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
    connection.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
    if data is not None and "Content-Length" not in sent:
        sent["Content-Length"] = str(len(data))
    for name, value in sent.items():
        if value is not None:
            connection.putheader(name, value)
    connection.endheaders()
    try:
        connection.send(data or b"")
    except OSError:
        pass  # refused before it was all sent
    reply = connection.getresponse()
    return reply.status, reply.read(), reply.headers


def test_the_add_on_gets_through(port, tabs):
    status, body, _ = call(port)
    assert (status, body) == (204, b"")
    assert tabs.current()[0].playing
    status, body, _ = call(port, "GET", "/blocklist", None, Origin=None)
    assert status == 200 and json.loads(body) == {"sites": ["mybank.com"], "words": ["participant"]}


@pytest.mark.parametrize("headers, status", [
    ({"Authorization": None}, 401),
    ({"Authorization": "Bearer wrong"}, 401),
    ({"Authorization": "Bearer "}, 401),
    ({"Authorization": f"Basic {ADDON_KEY}"}, 401),
    ({"Authorization": f"Bearer {ADDON_KEY}\u00e9"}, 401),
    ({"Origin": "https://evil.example"}, 403),
    ({"Origin": "http://127.0.0.1:8421"}, 403),
    ({"Origin": "null"}, 403),
    ({"Origin": "https://evil.example/moz-extension://"}, 403),
    ({"Host": "evil.example"}, 403),
    ({"Host": "127.0.0.1.evil.example:8421"}, 403),
    ({"Host": "127.0.0.1"}, 403),
    ({"Host": None}, 403),
    ({"Content_Type": "text/plain"}, 400),
    ({"Content_Type": None}, 400),
    ({"Content_Length": str(MAX_BODY + 1)}, 413),
    ({"Content_Length": "9" * 5000}, 413),
    ({"Content_Length": "-1"}, 411),
    ({"Content_Length": "ten"}, 411),
], ids=lambda value: str(value)[:80])
def test_what_is_refused(port, tabs, headers, status):
    got, body, _ = call(port, **headers)
    assert got == status
    assert set(json.loads(body)["error"]) == {"code", "message"}
    assert tabs.current() == ()
    assert ADDON_KEY.encode() not in body


def test_a_web_page_gets_no_permission_to_call(port):
    """What a browser asks first when a page tries to send the key or JSON."""
    status, _, headers = call(port, "OPTIONS", body=None, Origin="https://evil.example", Authorization=None,
                              Access_Control_Request_Method="POST")
    assert status == 501
    for path in ("/tabs", "/blocklist"):
        headers = call(port, "GET", path, None, Origin="https://evil.example")[2]
        assert not [name for name in headers if name.lower().startswith("access-control")]


@pytest.mark.parametrize("method, path", [
    ("GET", "/tabs"), ("POST", "/blocklist"), ("GET", "/"), ("GET", "/blocklist?x"), ("GET", "/../config.toml"),
    ("GET", "http://127.0.0.1/blocklist"),
])
def test_other_calls_do_nothing(port, method, path):
    assert call(port, method, path)[0] == 404


@pytest.mark.parametrize("body", [b"", b"{", b"\xff\xfe", b"[" * 100_000, b"null", b'{"tabs": 1}', b'{"tabs": [{}]}'],
                         ids=["empty", "half", "not text", "deep", "null", "no list", "an empty tab"])
def test_a_broken_body(port, tabs, body):
    assert call(port, body=body)[0] == 400
    assert tabs.current() == ()


def test_the_largest_body_there_can_be(port, tabs):
    body = json.dumps(LIST).encode()
    assert call(port, body=body + b" " * (MAX_BODY - len(body)))[0] == 204


def test_not_ready_without_a_block_list(port, tabs):
    tabs._settings = None
    assert call(port)[0] == 503
    assert call(port, "GET", "/blocklist", None)[0] == 503


def test_only_this_pc_can_reach_it(port):
    others = {info[4][0] for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)}
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        try:
            probe.connect(("192.0.2.1", 9))   # sends nothing, only picks the address this PC would use
            others.add(probe.getsockname()[0])
        except OSError:
            pass
    others = {address for address in others if not address.startswith("127.")}
    if not others:
        pytest.skip("this machine has no other address")
    for address in others:
        with pytest.raises(OSError):
            socket.create_connection((address, port), timeout=2)


def test_a_web_page_cannot_keep_the_port_busy(port):
    """A browser opens 6 connections to one address, and a page can keep opening new ones."""
    stop = threading.Event()

    def keep_busy():
        while not stop.is_set():
            with socket.create_connection(("127.0.0.1", port)):
                stop.wait(0.5)

    pages = [threading.Thread(target=keep_busy) for _ in range(6 * 3)]  # in three browsers
    for page in pages:
        page.start()
    time.sleep(0.3)
    answers = [call(port)[0] for _ in range(20)]
    stop.set()
    for page in pages:
        page.join()
    assert answers == [204] * 20


def test_callers_that_hang_do_not_block_the_add_on_for_long(port, monkeypatch):
    monkeypatch.setattr(module, "SILENT", 1)
    before = threading.active_count()
    hanging = [socket.create_connection(("127.0.0.1", port)) for _ in range(60)]
    for connection in hanging:
        try:
            connection.sendall(b"POST /tabs HTTP/1.1\r\n")
        except OSError:
            pass  # turned away already
    assert threading.active_count() - before <= 2 * module.MOST_AT_ONCE  # each call has a timer too
    time.sleep(1.5)
    assert call(port)[0] == 204
    for connection in hanging:
        connection.close()


def test_a_caller_cannot_drag_it_out_byte_by_byte(port, monkeypatch):
    monkeypatch.setattr(module, "SLOWEST", 1)
    start = time.monotonic()
    with socket.create_connection(("127.0.0.1", port)) as slow, pytest.raises(OSError):
        while time.monotonic() - start < 5:
            slow.sendall(b"P")
            time.sleep(0.1)
    assert time.monotonic() - start < 3


def test_callers_that_leave_halfway(port):
    for _ in range(50):
        with socket.create_connection(("127.0.0.1", port)) as connection:
            connection.sendall(f"POST /tabs HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nAuthorization: Bearer {ADDON_KEY}\r\n"
                               "Content-Type: application/json\r\nContent-Length: 1000\r\n\r\n{".encode())
    time.sleep(0.2)
    assert call(port)[0] == 204


def test_nothing_sent_is_logged_or_printed(port, caplog, capfd):
    caplog.set_level(logging.DEBUG)
    call(port, body=tab_list(tab("https://a.example/sam-lee", title="Sam Lee")))
    call(port, path="/sam-lee")
    call(port, body=b'{"tabs": "Sam Lee"}')
    call(port, Authorization="Bearer sam-lee")
    out = capfd.readouterr()
    assert "sam" not in (caplog.text + out.out + out.err).lower()


def test_another_program_on_the_port_does_not_stop_the_watcher(tabs, caplog, monkeypatch):
    monkeypatch.setattr(module, "TRY_AGAIN_SECONDS", 0.1)
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        number = taken.getsockname()[1]
        receiver = Receiver(ADDON_KEY, tabs, number)
        receiver.start()
        time.sleep(0.5)
        assert receiver.port is None
    end = time.monotonic() + 10
    while receiver.port is None and time.monotonic() < end:
        time.sleep(0.05)
    assert call(number)[0] == 204
    receiver.close()
    assert caplog.text.count("is taken") == 1


def test_nobody_else_can_take_the_port(port):
    """On Windows, two programs can share a port unless the first one says no."""
    with socket.socket() as thief:
        thief.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        with pytest.raises(OSError):
            thief.bind(("127.0.0.1", port))
            thief.listen()
