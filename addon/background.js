"use strict";

/* global describe */

const WATCHER = "http://127.0.0.1:8421";
const LARGEST_BODY = 250 * 1024; // the watcher takes 256 KB
const MOST_OFTEN = 1000; // milliseconds between two lists
const HEARTBEAT = 30 * 1000;
const READ_BLOCK_LIST = 10 * 60 * 1000;

let key = null;
let blockList = null; // nothing is sent without it
let readAgainAt = 0;
let status = "no_key"; // no_key, no_reply, wrong_key, waiting or connected
let lastSent = 0;
let timer = null;
let sending = false;
let changed = false;

async function call(method, path, body) {
  const headers = { Authorization: `Bearer ${key}` };
  if (body) headers["Content-Type"] = "application/json";
  const reply = await fetch(WATCHER + path, {
    method,
    headers,
    body,
    cache: "no-store",
    credentials: "omit",
    redirect: "error",
    referrerPolicy: "no-referrer",
    signal: AbortSignal.timeout(5000),
  });
  if (reply.status === 401 || reply.status === 403) status = "wrong_key";
  else if (reply.status === 503) status = "waiting";
  else if (reply.ok) status = "connected";
  else status = "no_reply";
  return reply;
}

async function readBlockList() {
  const isTexts = (value) => Array.isArray(value) && value.every((item) => typeof item === "string");
  const askedWith = key;
  try {
    const reply = await call("GET", "/blocklist");
    // After a refusal, wait the full 10 minutes or for another key. Otherwise try again soon.
    readAgainAt = Date.now() + (reply.status < 500 ? READ_BLOCK_LIST : 0);
    if (!reply.ok) return;
    const { sites, words } = await reply.json();
    if (isTexts(sites) && isTexts(words) && askedWith === key) blockList = { sites, words };
  } catch {
    status = "no_reply";
  }
}

async function openTabs() {
  const windows = await browser.windows.getAll({ populate: true });
  return windows
    .filter((window) => !window.incognito)
    .flatMap((window) => window.tabs.map((tab) => [tab, window.focused]))
    .filter(([tab]) => !tab.incognito)
    .map(([tab, focused]) => describe(tab, focused, blockList));
}

/** The whole list, unless it's too big. Then the tabs you see or hear come first. */
function toBody(tabs) {
  const weight = (tab) => Number(tab.active) + Number(tab.audible);
  let left = LARGEST_BODY;
  const texts = [];
  for (const tab of tabs.sort((a, b) => weight(b) - weight(a))) {
    const text = JSON.stringify(tab);
    left -= new TextEncoder().encode(text).length + 1;
    if (left < 0) break;
    texts.push(text);
  }
  const now = `${new Date().toISOString().slice(0, 19)}Z`;
  return `{"sent_at":"${now}","tabs":[${texts.join(",")}]}`;
}

async function send() {
  if (sending || !key) return;
  sending = true;
  changed = false;
  lastSent = Date.now();
  try {
    if (Date.now() >= readAgainAt) await readBlockList();
    if (blockList && key) await call("POST", "/tabs", toBody(await openTabs()));
  } catch {
    // The next change or heartbeat sends a newer list.
    status = "no_reply";
  } finally {
    sending = false;
    if (changed) soon();
  }
}

/** Many changes at once become one list, and there's at most one a second. */
function soon() {
  changed = true;
  if (timer !== null || sending) return;
  timer = setTimeout(() => {
    timer = null;
    send();
  }, Math.max(100, lastSent + MOST_OFTEN - Date.now()));
}

async function useKey() {
  key = (await browser.storage.local.get("key")).key ?? null;
  blockList = null;
  readAgainAt = 0;
  status = key ? "no_reply" : "no_key";
  soon();
}

browser.tabs.onUpdated.addListener(soon, { properties: ["audible", "mutedInfo", "title", "url"] });
for (const event of ["onCreated", "onRemoved", "onActivated", "onAttached"]) browser.tabs[event].addListener(soon);
browser.windows.onFocusChanged.addListener(soon);
browser.storage.onChanged.addListener(useKey);
browser.runtime.onMessage.addListener(async (message) => (message === "status" ? status : undefined));
setInterval(send, HEARTBEAT);
useKey();
