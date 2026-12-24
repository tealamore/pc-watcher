"use strict";

const MEANING = {
  no_key: "Paste the key to start. Until then, nothing is sent.",
  no_reply: "The watcher isn't answering. Is it running?",
  wrong_key: "The watcher doesn't know this key. Paste it again.",
  waiting: "The watcher is waiting for the block list from the assistant. Nothing is sent until it has it.",
  connected: "Connected.",
};

async function showStatus() {
  document.getElementById("status").textContent = MEANING[await browser.runtime.sendMessage("status")] ?? "";
}

document.getElementById("form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const input = document.getElementById("key");
  const key = input.value.trim();
  input.value = "";
  // Anything else can't be sent as a key, and would look like a watcher that isn't answering.
  if (!/^[\x21-\x7e]+$/.test(key)) {
    document.getElementById("status").textContent = "That doesn't look like a key.";
    return;
  }
  await browser.storage.local.set({ key });
});

showStatus();
setInterval(showStatus, 1000);
