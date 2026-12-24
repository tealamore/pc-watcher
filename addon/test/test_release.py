"""Packing, signing and releasing the add-on, against stand-ins for Mozilla and GitHub.

Nothing here reaches either of them.
"""
import base64
import email
import email.policy
import hashlib
import hmac
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ADDON = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ADDON / "tools"))
import pack  # noqa: E402
import sign  # noqa: E402

GUID = "pc-watcher-tabs@tealamore"
ISSUER, SECRET = "user:1:2", "the-secret"


def add_signature(package: bytes, change=None) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(package)) as old, zipfile.ZipFile(out, "w") as new:
        for name in old.namelist():
            data = old.read(name)
            new.writestr(name, change(name, data) if change else data)
        new.writestr("META-INF/mozilla.rsa", b"signature")
    return out.getvalue()


class Mozilla:
    """Follows Mozilla's documentation, and checks every call as strictly as it can."""

    def __init__(self):
        self.calls, self.problems, self.tokens = [], [], set()
        self.uploads, self.versions = {}, {}
        self.valid = True
        self.status = "public"          # of a version once it's looked at
        self.answers = {}               # call to status, for trouble
        self.trouble_left = 10**9
        self.sign = add_signature
        self.redirect_to = None
        mozilla = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                mozilla.answer(self, "GET")

            def do_POST(self):
                mozilla.answer(self, "POST")

            def do_PUT(self):
                mozilla.answer(self, "PUT")

            def log_message(self, *args):
                pass

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.host = f"http://127.0.0.1:{self._server.server_port}"
        self.url = f"{self.host}/api/v5/addons/"
        threading.Thread(target=self._server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()

    def close(self):
        self._server.shutdown()
        self._server.server_close()

    def known(self, header):
        match = re.fullmatch(r"JWT ([\w-]+)\.([\w-]+)\.([\w-]+)", header or "")
        if not match:
            return False
        def read(part):
            return base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))
        text = f"{match[1]}.{match[2]}".encode()
        if not hmac.compare_digest(read(match[3]), hmac.digest(SECRET.encode(), text, hashlib.sha256)):
            return False
        head, claims = json.loads(read(match[1])), json.loads(read(match[2]))
        return (head["alg"] == "HS256" and claims["iss"] == ISSUER and claims["exp"] - claims["iat"] <= 300
                and abs(claims["iat"] - time.time()) < 60)

    def answer(self, request, method):
        path = request.path
        body = request.rfile.read(int(request.headers.get("Content-Length") or 0))
        self.calls.append(f"{method} {path}")
        call = f"{method} {re.sub('[0-9a-f-]{36}', 'UUID', path)}"
        if not self.known(request.headers.get("Authorization")):
            return self.send(request, 401, {"detail": "Authentication credentials were not provided."})
        if call in self.answers and self.trouble_left > 0:
            self.trouble_left -= 1
            return self.send(request, self.answers[call], {"detail": "told to"})
        prefix = "/api/v5/addons/"
        if path.startswith("/files/"):
            if self.redirect_to:
                request.send_response(302)
                request.send_header("Location", self.redirect_to)
                request.send_header("Content-Length", "0")
                return request.end_headers()
            return self.send(request, 200, self.sign(self.versions[path.split("/")[2]]["package"]))
        path = path.removeprefix(prefix)
        if call == f"POST {prefix}upload/":
            return self.upload(request, body)
        if match := re.fullmatch(r"upload/([\w-]+)/", path):
            upload = self.uploads.get(match[1])
            upload["looks"] += 1
            processed = upload["looks"] > 1
            messages = [] if self.valid else [{"type": "error", "message": "eval is <b>bad</b>"}, {"type": "notice", "message": "fyi"}]
            return self.send(request, 200, {"uuid": match[1], "channel": "unlisted", "processed": processed,
                                            "valid": processed and self.valid, "validation": {"messages": messages} if processed else None})
        if call == f"PUT {prefix}addon/{GUID}/":
            sent = json.loads(body)
            if set(sent) != {"version"} or set(sent["version"]) != {"upload"}:
                self.problems.append(sent)
            package = self.uploads[sent["version"]["upload"]]["package"]
            manifest = json.loads(zipfile.ZipFile(io.BytesIO(package)).read("manifest.json"))
            number = manifest["version"]
            if number in self.versions:
                return self.send(request, 409, {"version": [f"Version {number} already exists."]})
            self.versions[number] = {"package": package, "looks": 0}
            return self.send(request, 201, {"guid": GUID, "version": self.version(number)})
        if match := re.fullmatch(rf"addon/{GUID}/versions/v?([\d.]+)/", path):
            number = match[1]
            if number.isdigit():   # an id, which web-ext uses: here it's the last number
                number = next(v for v in self.versions if v.endswith(f".{number}"))
            if number not in self.versions:
                return self.send(request, 404, {"detail": "Not found."})
            self.versions[number]["looks"] += 1
            return self.send(request, 200, self.version(number))
        self.problems.append(call)
        self.send(request, 404, {"detail": "Not found."})

    def upload(self, request, body):
        message = email.message_from_bytes(b"Content-Type: " + request.headers["Content-Type"].encode() + b"\r\n\r\n" + body,
                                           policy=email.policy.HTTP)
        parts = {part.get_param("name", header="content-disposition"): part for part in message.iter_parts()}
        if set(parts) != {"channel", "upload"} or parts["channel"].get_payload(decode=True).strip() != b"unlisted":
            self.problems.append("the upload")
        if not (parts["upload"].get_filename() or "").endswith((".zip", ".xpi")):
            return self.send(request, 400, {"upload": ["Unsupported file type"]})
        name = "00000000-0000-4000-8000-%012d" % len(self.uploads)
        self.uploads[name] = {"package": parts["upload"].get_payload(decode=True), "looks": 0}
        self.send(request, 201, {"uuid": name, "processed": False, "valid": False})

    def version(self, number):
        done = self.versions[number]["looks"] > 1
        return {"id": int(number.split(".")[-1]), "version": number, "edit_url": self.host,
                "file": {"status": self.status if done else "unreviewed", "url": f"{self.host}/files/{number}/x.xpi"}}

    def send(self, request, status, reply):
        data = reply if isinstance(reply, bytes) else json.dumps(reply).encode()
        request.send_response(status)
        request.send_header("Content-Length", str(len(data)))
        request.end_headers()
        request.wfile.write(data)


class Packing(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.file = Path(folder.name) / "a.zip"

    def test_everything_the_add_on_uses_and_nothing_else(self):
        pack.pack(self.file)
        inside = set(zipfile.ZipFile(self.file).namelist())
        own = {path.name for path in ADDON.iterdir() if path.suffix in (".js", ".html", ".css", ".json")}
        self.assertEqual(inside, own)

    def test_the_build_number_ends_the_version_and_changes_nothing_else(self):
        source = json.loads((ADDON / "manifest.json").read_text())
        self.assertEqual(pack.pack(self.file, 12), source["version"].rsplit(".", 1)[0] + ".12")
        packed = json.loads(zipfile.ZipFile(self.file).read("manifest.json"))
        self.assertEqual(packed | {"version": 0}, source | {"version": 0})

    def test_a_newer_build_replaces_an_older_one(self):
        # Firefox does that only when the ID stays the same and the version is higher.
        versions = []
        for build in (9, 10, 123):
            pack.pack(self.file, build)
            packed = json.loads(zipfile.ZipFile(self.file).read("manifest.json"))
            self.assertEqual(packed["browser_specific_settings"]["gecko"]["id"], GUID)
            versions.append(tuple(int(number) for number in packed["version"].split(".")))
        self.assertEqual(versions, sorted(set(versions)))

    def test_the_same_code_gives_the_same_file(self):
        pack.pack(self.file, 3)
        first = self.file.read_bytes()
        pack.pack(self.file, 3)
        self.assertEqual(self.file.read_bytes(), first)


class Signing(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.unsigned, self.signed = Path(folder.name) / "a.zip", Path(folder.name) / "a.xpi"
        pack.pack(self.unsigned, 7)
        self.mozilla = Mozilla()
        self.addCleanup(self.mozilla.close)

    def run_it(self, secret=SECRET, server=None):
        done = subprocess.run(
            [sys.executable, ADDON / "tools/sign.py", self.unsigned, self.signed, "--server", server or self.mozilla.url,
             "--patience", "0.5"], env=os.environ | {"AMO_JWT_ISSUER": ISSUER, "AMO_JWT_SECRET": secret, "NO_PROXY": "*"},
            capture_output=True, text=True, timeout=60)
        self.assertEqual(done.stderr, "")
        self.assertEqual(self.mozilla.problems, [])
        self.assertNotIn(SECRET, done.stdout)
        return done.returncode, done.stdout

    def sent(self):
        return [call for call in self.mozilla.calls if call.startswith(("POST", "PUT"))]

    def test_the_first_time(self):
        code, said = self.run_it()
        self.assertEqual((code, said.splitlines()[-1]), (0, "Signed."))
        self.assertIn("META-INF/mozilla.rsa", zipfile.ZipFile(self.signed).namelist())
        self.assertEqual(self.mozilla.versions["1.0.7"]["package"], self.unsigned.read_bytes())

    def test_mozilla_takes_its_time_and_a_later_run_picks_it_up(self):
        self.mozilla.status = "unreviewed"
        for _ in range(2):
            code, said = self.run_it()
            self.assertEqual(code, 0)
            self.assertIn("::notice::Not signed yet", said)
            self.assertFalse(self.signed.exists())
        self.mozilla.status = "public"
        self.assertEqual(self.run_it()[0], 0)
        self.assertTrue(self.signed.exists())
        self.assertEqual(len(self.sent()), 2)   # one upload and one version in three runs

    def test_trouble_at_mozilla_is_not_a_failure(self):
        for call in ("GET /api/v5/addons/addon/pc-watcher-tabs@tealamore/versions/v1.0.7/", "POST /api/v5/addons/upload/",
                     "PUT /api/v5/addons/addon/pc-watcher-tabs@tealamore/", "GET /api/v5/addons/upload/UUID/"):
            for status in (429, 503):
                with self.subTest(call=call, status=status):
                    self.mozilla.answers = {call: status}
                    code, said = self.run_it()
                    self.assertEqual(code, 0)
                    self.assertIn("::notice::", said)
                    self.assertFalse(self.signed.exists())
        self.mozilla.answers = {}
        self.assertEqual(self.run_it()[0], 0)
        self.assertTrue(self.signed.exists())

    def test_one_bad_moment_while_waiting(self):
        self.mozilla.answers = {"GET /api/v5/addons/upload/UUID/": 502}
        self.mozilla.trouble_left = 2
        self.assertEqual(self.run_it()[0], 0)
        self.assertTrue(self.signed.exists())

    def test_a_reply_that_breaks_off(self):
        whole = self.mozilla.send

        def cut(request, status, reply):
            request.send_response(status)
            request.send_header("Content-Length", "5000")
            request.end_headers()
            request.wfile.write(b"{")
            request.close_connection = True

        self.mozilla.send = cut
        code, said = self.run_it()
        self.assertEqual(code, 0)
        self.assertIn("no answer from Mozilla", said)
        self.mozilla.send = lambda request, status, reply: (cut if isinstance(reply, bytes) else whole)(request, status, reply)
        code, said = self.run_it()   # everything went well until the signed file itself
        self.assertEqual(code, 0)
        self.assertIn("no answer from Mozilla", said)
        self.assertFalse(self.signed.exists())
        self.mozilla.send = whole
        self.assertEqual(self.run_it()[0], 0)
        self.assertTrue(self.signed.exists())

    def test_nobody_answers(self):
        code, said = self.run_it(server="http://127.0.0.1:9/api/")
        self.assertEqual(code, 0)
        self.assertIn("no answer from Mozilla", said)

    def test_what_needs_somebody_to_look(self):
        def spoil(name, data):
            return data + b"//" if name == "background.js" else data

        for name, change, expected in (
            ("wrong keys", {}, "Check the two keys"),
            ("errors", {"valid": False}, "eval is"),
            ("rejected", {"status": "disabled"}, "rejected or disabled"),
            ("changed code", {"sign": lambda package: add_signature(package, spoil)}, "isn't what was sent"),
            ("not signed", {"sign": lambda package: package}, "isn't signed"),
            ("not an add-on", {"sign": lambda package: b"<html>"}, "isn't an add-on"),
            ("agreement", {"answers": {"POST /api/v5/addons/upload/": 403}}, "answered 403: "),
        ):
            with self.subTest(name):
                self.mozilla.versions.clear()
                vars(self.mozilla).update({"valid": True, "status": "public", "sign": add_signature, "answers": {}} | change)
                code, said = self.run_it(secret="wrong" if name == "wrong keys" else SECRET)
                self.assertEqual(code, 1)
                self.assertIn("::error::", said)
                self.assertIn(expected, said)
                self.assertFalse(self.signed.exists())

    def test_the_keys_never_follow_a_download_to_another_server(self):
        seen = []

        class Elsewhere(BaseHTTPRequestHandler):
            def do_GET(self):
                seen.append(self.headers.get("Authorization"))
                self.send_response(404)
                self.end_headers()

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Elsewhere)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.mozilla.redirect_to = f"http://127.0.0.1:{server.server_port}/x.xpi"
        code, said = self.run_it()
        self.assertEqual((code, seen), (1, []))
        self.assertIn("without https", said)
        # An https one would be followed, without the key.
        request = sign.urllib.request.Request("https://a.example/x")
        request.add_unredirected_header("Authorization", "JWT x")
        follow = sign._SameHost().redirect_request
        self.assertFalse(follow(request, None, 302, "", {}, "https://b.example/x").has_header("Authorization"))
        self.assertTrue(follow(request, None, 302, "", {}, "https://a.example/y").has_header("Authorization"))

    def test_an_address_on_another_server_is_not_even_asked(self):
        version = self.mozilla.version
        self.mozilla.version = lambda number: version(number) | {"file": {"status": "public", "url": "http://127.0.0.1:1/x"}}
        code, said = self.run_it()
        self.assertEqual(code, 1)
        self.assertIn("another server", said)


GH = r"""#!/usr/bin/env python3
# Stands in for GitHub's command line tool. Keeps the releases in one file.
import json, os, pathlib, shutil, sys
here = pathlib.Path(os.environ["FAKE"]); store = here / "releases.json"
releases = json.loads(store.read_text()) if store.exists() else []
a = sys.argv[1:]
with open(here / "calls", "a") as f: f.write(" ".join(a) + "\n")
def find(tag): return next(r for r in releases if r["tag_name"] == tag)
def add(r, file):
    (here / r["tag_name"]).mkdir(exist_ok=True); shutil.copy(file, here / r["tag_name"])
    r["assets"] = [x for x in r["assets"] if x["name"] != file] + [{"name": file}]
if a[:2] == ["api", "repos/me/it/releases/latest"]:
    if not any(r["latest"] for r in releases): print('{"message": "Not Found"}'); sys.exit(1)
    print(json.dumps(next(r for r in releases if r["latest"])))
elif a[:2] == ["api", "repos/me/it/releases?per_page=1"] and a[2:] == ["--jq", ".[0] // empty"]:
    if releases: print(json.dumps(releases[0]))
elif a[:2] == ["release", "create"]:
    r = {"tag_name": a[2], "assets": [], "latest": "--latest=true" in a}
    if r["latest"]:
        for o in releases: o["latest"] = False
    releases.insert(0, r); add(r, a[3])
elif a[:2] == ["release", "upload"]: add(find(a[2]), a[3])
elif a[:2] == ["release", "edit"] and a[3:] == ["--latest"]:
    for o in releases: o["latest"] = o["tag_name"] == a[2]
elif a[:2] == ["release", "download"]: shutil.copy(here / a[2] / a[4], a[4])
else: sys.exit(f"unknown: {a}")
store.write_text(json.dumps(releases))
"""


@unittest.skipUnless(sys.platform == "linux" and shutil.which("jq"), "the release steps run on GitHub's Linux machines")
class Releasing(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.work, self.fake = Path(folder.name) / "work", Path(folder.name) / "fake"
        self.work.mkdir()
        self.fake.mkdir()
        (self.fake / "gh").write_text(GH)
        (self.fake / "gh").chmod(0o755)

    def step(self, *arguments):
        done = subprocess.run([ADDON / "tools/release.sh", *arguments], cwd=self.work, capture_output=True, text=True,
                              env={"PATH": f"{self.fake}:{os.environ['PATH']}", "FAKE": str(self.fake), "GH_REPO": "me/it"})
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        return done.stdout

    def make(self, number):
        (self.work / "pc-watcher-tabs-unsigned.zip").write_text(f"build {number}")
        self.step("make", f"addon-{number}", "0123456789abcdef")

    def add_signed(self, tag):
        (self.work / "pc-watcher-tabs.xpi").write_text("signed")
        self.step("signed", tag)

    def latest(self):
        found = [r for r in json.loads((self.fake / "releases.json").read_text()) if r["latest"]]
        self.assertEqual(len(found), 1)
        return found[0]["tag_name"], len(found[0]["assets"])

    def test_without_keys_the_link_leads_to_the_newest_build(self):
        for number in (1, 2):
            self.make(number)
            self.assertEqual(self.latest(), (f"addon-{number}", 1))

    def test_the_link_only_ever_moves_from_one_signed_file_to_the_next(self):
        self.assertEqual(self.step("unsigned"), "")   # no release at all
        self.make(1)
        (self.work / "pc-watcher-tabs-unsigned.zip").unlink()
        self.assertEqual(self.step("unsigned"), "tag=addon-1\n")
        self.assertEqual((self.work / "pc-watcher-tabs-unsigned.zip").read_text(), "build 1")
        self.add_signed("addon-1")
        self.assertEqual(self.latest(), ("addon-1", 2))
        self.assertEqual(self.step("unsigned"), "")   # nothing left to sign
        self.make(2)                                  # Mozilla takes its time with this one
        self.assertEqual(self.latest(), ("addon-1", 2))
        self.make(3)
        self.assertEqual(self.step("unsigned"), "tag=addon-3\n")
        self.add_signed("addon-3")
        self.assertEqual(self.latest(), ("addon-3", 2))


class Workflow(unittest.TestCase):
    """The rules that keep the Mozilla keys safe, so that a later change can't quietly drop one."""

    def test_the_keys(self):
        folder = ADDON.parent / ".github" / "workflows"
        release = (folder / "addon-release.yml").read_text()
        for path in folder.glob("*.yml"):
            text = path.read_text()
            self.assertNotIn("pull_request_target", text)
            for used in re.findall(r"uses: (\S+)", text):
                self.assertRegex(used, r"@[0-9a-f]{40}$")
            if path.name != "addon-release.yml":
                self.assertNotIn("secrets.", text)
        self.assertNotIn("pull_request:", release)
        self.assertIn("if: github.ref == 'refs/heads/main'", release)
        self.assertIn('--build "$GITHUB_RUN_NUMBER"', release)
        steps = [step for step in release.split("\n      - ") if "${{ secrets." in step.split("steps:")[-1]]
        self.assertEqual(len(steps), 1)
        self.assertNotIn("GH_TOKEN", steps[0])


if __name__ == "__main__":
    unittest.main()
