"use strict";

const assert = require("node:assert/strict");
const test = require("node:test");
const { describe, isBlocked } = require("../filter.js");
const cases = require("./filter_cases.json");

const NONE = { sites: [], words: [] };

function tab(url, title = "A title", more = {}) {
  return { id: 7, windowId: 2, url, title, active: true, audible: false, mutedInfo: { muted: false }, ...more };
}

for (const [url, title] of cases.blocked) {
  test(`blocked: ${url} ${title}`, () => {
    assert.equal(isBlocked(url, title, cases), true);
    const said = describe(tab(url, title), true, cases);
    assert.deepEqual([said.blocked, said.url, said.title], [true, null, null]);
  });
}

for (const [url, title] of cases.allowed) {
  test(`not blocked: ${url} ${title}`, () => assert.equal(isBlocked(url, title, cases), false));
}

test("one tab, exactly as in the contract", () => {
  assert.deepEqual(describe(tab("https://www.youtube.com/watch?v=abc#t=3", "Song", { audible: true }), false, NONE), {
    tab_id: 7, window_id: 2, blocked: false, url: "https://www.youtube.com/watch", title: "Song",
    active: true, window_focused: false, audible: true, muted: false,
  });
});

test("searches, sign-in codes and passwords are dropped from an address", () => {
  const said = describe(tab("https://me:secret@example.org:8443/a/b?q=secret&code=secret#secret"), true, NONE);
  assert.equal(said.url, "https://example.org:8443/a/b");
});

test("a blocked word in the dropped part still blocks", () => {
  assert.equal(isBlocked("https://search.example/?q=participant%2014", "Search", cases), true);
});

for (const url of ["file:///C:/students/lee.pdf", "about:config", "data:text/html,secret", "blob:https://a.example/1",
  "moz-extension://x/y", "javascript:secret", "view-source:https://a.example/secret", undefined, ""]) {
  test(`not a web page: ${url}`, () => {
    const said = describe(tab(url, "secret"), true, NONE);
    assert.deepEqual([said.blocked, said.url, said.title], [false, null, null]);
  });
}

test("long titles and addresses are cut, never through an emoji", () => {
  const said = describe(tab(`https://a.example/${"x".repeat(5000)}`, `${"y".repeat(299)}\u{1F600}`), true, NONE);
  assert.ok(said.url.length <= 1000 && said.title.length <= 300);
  assert.equal(said.title.isWellFormed(), true);
});
