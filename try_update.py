import hashlib, json, pathlib, sys, tempfile, threading, time, zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
sys.path[:0] = ["addon/test", "addon/tools"]
import firefox, pack
ID = "pc-watcher-tabs@tealamore"; HOST = "http://127.0.0.1:8499"
tmp = pathlib.Path(tempfile.mkdtemp()); calls = []; good = [True]
firefox.PREFERENCES |= {"xpinstall.signatures.required": False, "extensions.checkUpdateSecurity": False}
real_pack = pack.pack
def make(n):
    a, b = tmp / f"{n}.zip", tmp / f"{n}.xpi"
    real_pack(a, n, "https://home.example.ts.net/updates/addon.json")
    with zipfile.ZipFile(a) as i, zipfile.ZipFile(b, "w") as o:
        for name in i.namelist():
            o.writestr(name, i.read(name).replace(b"https://home.example.ts.net/updates", HOST.encode() + b"/updates"))
    return b
old, new = make(5), make(6)
class H(BaseHTTPRequestHandler):
    def do_GET(self):
        calls.append(self.path)
        # The same bytes and headers as the real assistant sent for its version 6.
        if self.path.startswith("/updates/addon.json"):
            h = hashlib.sha256(new.read_bytes()).hexdigest() if good[0] else "0" * 64
            data = json.dumps({"addons": {ID: {"updates": [{"version": "1.0.6", "update_hash": f"sha256:{h}",
                              "update_link": HOST + "/updates/addon/6.xpi"}]}}}, separators=(",", ":")).encode()
            kind = "application/json"
        elif self.path == "/updates/addon/6.xpi":
            data, kind = new.read_bytes(), "application/x-xpinstall"
        else:
            return self.send_error(404)
        self.send_response(200); self.send_header("Content-Type", kind); self.send_header("Content-Length", str(len(data)))
        self.end_headers(); self.wfile.write(data)
    def log_message(self, *a): pass
threading.Thread(target=ThreadingHTTPServer(("127.0.0.1", 8499), H).serve_forever, daemon=True).start()
class F(firefox.Firefox):
    def _do(self, method, path, body=None):
        if path == "/moz/addon/install": body = {"path": str(old), "temporary": False}
        return super()._do(method, path, body)
f = F(tmp / "profile"); print("Firefox", f.version, flush=True)
LOOK = """const {AddonManager} = ChromeUtils.importESModule("resource://gre/modules/AddonManager.sys.mjs");
const a = await AddonManager.getAddonByID(args[0]); """
def state(): return f.inside(LOOK + "return [a.version, a.temporarilyInstalled, a.isActive, a.updateURL];", ID)
print("before", state(), flush=True)
f.give_key("a-key-that-stays"); time.sleep(1)
UPDATE = LOOK + """const i = await new Promise((done) => a.findUpdates({onUpdateAvailable: (_, i) => done(i), onNoUpdateAvailable: () => done('no update'),
  onUpdateFinished: (_, e) => e && done('error ' + e)}, AddonManager.UPDATE_WHEN_PERIODIC_UPDATE));
if (typeof i === 'string') return i; try { await i.install(); return 'installed ' + i.version; } catch (e) { return 'refused, error ' + i.error; }"""
f.open("about:blank")   # updating closes the add-on's own page
good[0] = False; print("wrong hash:", f.inside(UPDATE, ID), state()[0], flush=True)
good[0] = True; calls.clear(); print("right hash:", f.inside(UPDATE, ID), flush=True); time.sleep(2)
print("after", state(), "calls", calls, flush=True)
f.open(f"moz-extension://{firefox.ADDON_HOST}/options.html"); time.sleep(1)
print("key kept:", f.run("return document.getElementById('key').value"), "| status:", f.addon_status(), flush=True)
print("then:", f.inside(UPDATE, ID)); f.close(); print("DONE")
