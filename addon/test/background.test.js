"use strict";

// The add-on's logic with a pretend Firefox and a clock the test can turn.
// The real Firefox is in test_firefox.py.

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const CODE = ["filter.js", "background.js"].map((name) => fs.readFileSync(path.join(__dirname, "..", name), "utf8"));
const LIST = { sites: ["mybank.com"], words: ["participant"] };

function tab(id, url, more = {}) {
  return { id, windowId: 1, url, title: `Title ${id}`, active: false, audible: false, mutedInfo: { muted: false },
    incognito: false, ...more };
}

class Pretend {
  constructor(t, { key = "good", windows = [], answer } = {}) {
    t.mock.timers.enable({ apis: ["setTimeout", "setInterval", "Date"], now: 1_000_000 });
    this.clock = t.mock.timers;
    this.windows = windows;
    this.calls = [];
    this.blockList = LIST;
    this.answer = answer ?? (() => 200);
    this.stored = key ? { key } : {};
    const event = () => ({ listeners: [], addListener(f) { this.listeners.push(f); } });
    this.browser = {
      tabs: { onUpdated: event(), onCreated: event(), onRemoved: event(), onActivated: event(), onAttached: event() },
      windows: { onFocusChanged: event(), getAll: async () => structuredClone(this.windows) },
      storage: { onChanged: event(), local: { get: async () => ({ ...this.stored }) } },
      runtime: { onMessage: event() },
    };
    const context = vm.createContext({
      browser: this.browser, URL, TextEncoder, AbortSignal: { timeout: () => undefined }, Date, setTimeout, setInterval,
      console: { log: assert.fail, error: assert.fail, warn: assert.fail },
      fetch: async (url, options) => this.fetch(url, options),
    });
    for (const code of CODE) vm.runInContext(code, context);
  }

  async fetch(url, { method, headers, body }) {
    const call = { at: Date.now(), what: `${method} ${url}`, key: headers.Authorization, body: body && JSON.parse(body), size: body?.length };
    this.calls.push(call);
    const status = this.answer(call);
    if (!status) throw new TypeError("NetworkError");
    return { status, ok: status < 300, json: async () => this.blockList };
  }

  get lists() {
    return this.calls.filter((call) => call.what === "POST http://127.0.0.1:8421/tabs");
  }

  change() {
    this.browser.tabs.onUpdated.listeners[0](1, {}, {});
  }

  async pass(milliseconds, step = 100) {
    for (let passed = 0; passed < milliseconds; passed += step) {
      this.clock.tick(step);
      for (let i = 0; i < 20; i++) await Promise.resolve();
    }
  }

  async status() {
    return this.browser.runtime.onMessage.listeners[0]("status");
  }
}

const window = (tabs, more = {}) => ({ id: 1, focused: true, incognito: false, tabs, ...more });

test("reads the block list first, then sends every tab", async (t) => {
  const pc = new Pretend(t, { windows: [window([tab(1, "https://a.example/?q=1"), tab(2, "https://mybank.com/")])] });
  await pc.pass(500);
  assert.deepEqual(pc.calls.map((call) => call.what),
    ["GET http://127.0.0.1:8421/blocklist", "POST http://127.0.0.1:8421/tabs"]);
  assert.equal(pc.calls[1].key, "Bearer good");
  assert.match(pc.calls[1].body.sent_at, /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$/);
  assert.deepEqual(pc.calls[1].body.tabs.map((said) => [said.tab_id, said.blocked, said.url]),
    [[1, false, "https://a.example/"], [2, true, null]]);
  assert.equal(await pc.status(), "connected");
});

test("nothing private is ever sent, even if Firefox handed it over", async (t) => {
  const pc = new Pretend(t, { windows: [
    window([tab(1, "https://secret.example/", { incognito: true })], { incognito: true }),
    window([tab(2, "https://secret.example/", { incognito: true }), tab(3, "https://a.example/")]),
  ] });
  await pc.pass(500);
  assert.deepEqual(pc.lists[0].body.tabs.map((said) => said.tab_id), [3]);
  assert.ok(!JSON.stringify(pc.calls).includes("secret"));
});

for (const [name, answer, blockList, status] of [
  ["the watcher is off", () => 0, LIST, "no_reply"],
  ["the watcher isn't ready", () => 503, LIST, "waiting"],
  ["the key is wrong", () => 401, LIST, "wrong_key"],
  ["the block list is broken", () => 200, { sites: null, words: [] }, null],
  ["the block list is missing a part", () => 200, { sites: [] }, null],
]) {
  test(`no tab is sent while ${name}`, async (t) => {
    const pc = new Pretend(t, { windows: [window([tab(1, "https://a.example/")])], answer });
    pc.blockList = blockList;
    for (let i = 0; i < 20; i++) {
      pc.change();
      await pc.pass(5000);
    }
    assert.equal(pc.lists.length, 0);
    assert.ok(pc.calls.length > 0);
    if (status) assert.equal(await pc.status(), status);
  });
}

test("no key, no calls", async (t) => {
  const pc = new Pretend(t, { key: null });
  await pc.pass(60_000, 1000);
  assert.equal(pc.calls.length, 0);
  assert.equal(await pc.status(), "no_key");
});

test("a wrong key isn't tried over and over, and a new one works at once", async (t) => {
  const pc = new Pretend(t, { key: "bad", answer: (call) => (call.key === "Bearer good" ? 200 : 401) });
  for (let i = 0; i < 100; i++) {
    pc.change();
    await pc.pass(5000, 500);
  }
  assert.equal(pc.calls.length, 1);
  pc.stored = { key: "good" };
  await pc.browser.storage.onChanged.listeners[0]();
  await pc.pass(2000);
  assert.equal(pc.lists.length, 1);
});

test("when the watcher comes back, sending starts by itself", async (t) => {
  let on = false;
  const pc = new Pretend(t, { windows: [window([tab(1, "https://a.example/")])], answer: () => (on ? 200 : 0) });
  await pc.pass(60_000, 1000);
  on = true;
  await pc.pass(31_000, 1000);
  assert.ok(pc.lists.length >= 1);
  assert.equal(await pc.status(), "connected");
});

test("a storm of changes makes at most one list a second, and the last change gets through", async (t) => {
  const pc = new Pretend(t, { windows: [window([tab(1, "https://a.example/")])] });
  await pc.pass(2000);
  const before = pc.lists.length;
  for (let i = 0; i < 1000; i++) {
    pc.windows[0].tabs[0].title = `Change ${i}`;
    pc.change();
    await pc.pass(10, 10);
  }
  await pc.pass(2000);
  const sent = pc.lists.slice(before);
  assert.ok(sent.length >= 9 && sent.length <= 12, `${sent.length} lists`);
  for (let i = 1; i < sent.length; i++) assert.ok(sent[i].at - sent[i - 1].at >= 1000);
  assert.equal(sent.at(-1).body.tabs[0].title, "Change 999");
});

test("every 30 seconds without a change, and the block list every 10 minutes", async (t) => {
  const pc = new Pretend(t, { windows: [window([tab(1, "https://a.example/")])] });
  await pc.pass(3_600_000, 1000);
  assert.ok(pc.lists.length >= 119 && pc.lists.length <= 122, `${pc.lists.length} lists`);
  const reads = pc.calls.length - pc.lists.length;
  assert.ok(reads >= 6 && reads <= 7, `${reads} reads`);
});

test("a newer block list is used", async (t) => {
  const pc = new Pretend(t, { windows: [window([tab(1, "https://later.example/")])] });
  await pc.pass(1000);
  pc.blockList = { sites: ["later.example"], words: [] };
  await pc.pass(11 * 60_000, 1000);
  assert.equal(pc.lists.at(-1).body.tabs[0].blocked, true);
});

test("thousands of tabs fit, with the ones you see and hear first", async (t) => {
  const tabs = Array.from({ length: 3000 }, (_, id) => tab(id, `https://a.example/${"é".repeat(200)}`, { title: "é".repeat(500) }));
  tabs[2998].audible = true;
  tabs[2999].active = true;
  const pc = new Pretend(t, { windows: [window(tabs)] });
  await pc.pass(500);
  const [list] = pc.lists;
  assert.ok(Buffer.byteLength(JSON.stringify(list.body)) <= 256 * 1024);
  assert.ok(list.body.tabs.length > 100);
  assert.deepEqual(list.body.tabs.slice(0, 2).map((said) => said.tab_id).sort(), [2998, 2999]);
});
