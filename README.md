# pc-watcher

Tells your home assistant when you're in a game, so it can ask you to pause for
a chore. It runs on your Windows PC as its own program, and talks to the
assistant only over the network. It stores nothing and decides nothing.

Built from the "Game-time chore reminder" spec. The calls it makes are in the
spec's section "The contract between the parts".

## What it sees and what it sends

Every 5 seconds it checks which program is in front and how long ago you last
used the keyboard or mouse. It reports when something changes, and every 30
seconds. A report looks like this:

```json
{
  "front": {"kind": "game", "program": "Hades.exe", "name": "Hades", "site": null, "since": "2026-12-24T00:10:05Z"},
  "playing": [],
  "idle_seconds": 4
}
```

- **Games:** anything in a Steam library, plus the programs on your list.
- **Window titles** are read only to check them against your blocked words. They
  are never sent, saved or logged. The titles of games and browsers aren't read
  at all.
- **Blocked programs and titles** are reported only as `blocked`.
- **Keys:** it never knows which keys you press, only when the last input was.
- **Games stay untouched:** it asks Windows for a program's path, with the least
  access Windows offers. It never reads a game's memory, adds code to it or
  presses anything. If Windows refuses, the program counts as not a game.
- **Until it has your block list** from the assistant, it reports nothing.

## Try it without the assistant

You need [Python](https://www.python.org/downloads/windows/) 3.12 or newer, and
nothing else. Open a terminal in this folder:

```
py -m pc_watcher show
```

It prints each report and sends nothing. Start a game, switch between programs,
and watch `front` change. Press Ctrl+C to stop.

To see it talk to something, make up a key, give it to the watcher with `setup`
as below, and run this in a second terminal. It poses as the assistant and
prints what it gets:

```
py tools/fake_assistant.py --key YOUR_KEY
```

## Run it

1. Give it the assistant's address and its own key for it:
   `py -m pc_watcher setup`. They're saved in `%LOCALAPPDATA%\pc-watcher`, which
   other accounts on the PC can't read.
2. Start it, and leave the window open: `py -m pc_watcher`
3. Once that works, stop it with Ctrl+C and have it start by itself when you
   sign in: `py -m pc_watcher autostart on`

After that it runs with no window.

| To | Run |
|---|---|
| Stop it | `py -m pc_watcher stop` |
| Stop it starting by itself | `py -m pc_watcher autostart off` |
| See if it's having trouble | open `%LOCALAPPDATA%\pc-watcher\watcher.log` |

The log says when it can't reach the assistant. It never says what you were doing.

Games that aren't on Steam, programs to ignore, the block list and the timings
are the assistant's settings, not this program's. The watcher picks up a change
within about half a minute.

## Known gaps

- Games from the Microsoft Store can show up as `ApplicationFrameHost.exe`.
- A controller may not count as input, so `idle_seconds` can grow while you
  play. That doesn't matter for a game it recognizes.

## Develop

```
pip install --require-hashes -r requirements-dev.txt
python -m pytest
```

Everything that calls Windows is in `pc_watcher/windows.py`. Its tests run only
on Windows, and GitHub runs them there for every pull request. The rest is
tested on any system, against a stand-in for the assistant that checks each
report against the contract.
