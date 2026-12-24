"use strict";

// What may be said about a tab. The watcher checks the same rules again, in
// pc_watcher/blocklist.py. Both are tested on the same examples, in filter_cases.json.

const LONGEST_TITLE = 300;
const LONGEST_ADDRESS = 1000;

/** The same for `José`, `JOSÉ` and an é made of two characters. */
function fold(text) {
  return text.normalize("NFKC").toUpperCase().toLowerCase().replaceAll("ς", "σ");
}

function decoded(address) {
  return address.replace(/(?:%[0-9a-f]{2})+/gi, (part) => {
    try {
      return decodeURIComponent(part);
    } catch {
      return part;
    }
  });
}

/** null for anything that isn't a web page, such as a file or Firefox's own pages. */
function webAddress(address) {
  try {
    const url = new URL(address);
    return ["http:", "https:"].includes(url.protocol) ? url : null;
  } catch {
    return null;
  }
}

function coversHost(site, host) {
  return host === site || host.endsWith(`.${site}`) || (!site.includes(".") && host.split(".").includes(site));
}

function isBlocked(address, title, blockList) {
  const url = webAddress(address);
  if (url) {
    const host = url.hostname.replace(/\.$/, "");
    if (blockList.sites.some((site) => coversHost(site, host))) return true;
  }
  // The whole address, with the part after ? and # that is dropped later.
  const text = fold(`${title ?? ""}\n${decoded(address ?? "")}`);
  return blockList.words.some((word) => text.includes(fold(word)));
}

/** One tab, as the contract with the watcher describes it. */
function describe(tab, windowFocused, blockList) {
  const url = webAddress(tab.url);
  const blocked = isBlocked(tab.url, tab.title, blockList);
  const said = {
    tab_id: tab.id,
    window_id: tab.windowId,
    blocked,
    url: null,
    title: null,
    active: tab.active,
    window_focused: windowFocused,
    audible: Boolean(tab.audible),
    muted: Boolean(tab.mutedInfo?.muted),
  };
  if (url && !blocked) {
    // Leaves out everything after ? and #, and a name or password in the address.
    said.url = `${url.origin}${url.pathname}`.slice(0, LONGEST_ADDRESS);
    // A half of an emoji at the cut would not survive the trip.
    said.title = (tab.title ?? "").slice(0, LONGEST_TITLE).toWellFormed();
  }
  return said;
}

if (typeof module !== "undefined") module.exports = { describe, isBlocked };
