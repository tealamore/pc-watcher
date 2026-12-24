# pc-watcher

Tells your home assistant when you're in a game or watching YouTube, so it can
ask you to pause for a chore. It runs on your Windows PC as its own program, and talks to the
assistant only over the network. It stores nothing and decides nothing.

Built from the "Game-time chore reminder" spec. The calls it makes are in the
spec's section "The contract between the parts".

## Download the Firefox add-on

**[pc-watcher-tabs-unsigned.zip](https://github.com/tealamore/pc-watcher/releases/latest/download/pc-watcher-tabs-unsigned.zip)**
is the newest build. GitHub makes one after every change.

- It's a test build. Firefox removes it whenever it restarts, and you load it again.
- **[pc-watcher-tabs.xpi](https://github.com/tealamore/pc-watcher/releases/latest/download/pc-watcher-tabs.xpi)**
  is the signed one, which stays and updates itself. It's there once you've done the
  [one-time setup](addon/README.md#one-time-setup-for-signing). From then on both links
  lead to the last build that Mozilla signed.
- This repository is private, so sign in to GitHub first, or the links say "Not
  Found".

[How to load it](addon/README.md#install-it).

## What it sees and what it sends

Every 5 seconds it checks which program is in front and how long ago you last
used the keyboard or mouse. It reports when something changes, and every 30
seconds. A report looks like this:

```json
{
  "front": {"kind": "game", "program": "Hades.exe", "name": "Hades", "site": null, "since": "2026-12-24T00:10:05Z"},
  "playing": [{"site": "youtube.com", "in_front": false, "since": "2026-12-23T23:30:00Z"}],
  "idle_seconds": 4
}
```

- **Games:** anything in a Steam library, plus the programs on your list. Well-known
  tools from Steam, such as Wallpaper Engine, [don't count](#not-a-game).
- **Window titles** are read only to check them against your blocked words. They
  are never sent, saved or logged. The titles of games and browsers aren't read
  at all.
- **Only games and video sites have a name there.** For any other program or site,
  the assistant hears `other` or `browser` and nothing more. Going from one to
  another isn't reported at all.
- **Firefox tabs** come from a small add-on in [addon](addon/README.md). The
  assistant hears which video sites are making sound, and whether one is in front
  of you. The watcher uses a page's title and address once, to find the site and
  check the block list, and then lets go of them.
- **Blocked programs, sites and titles** are reported only as `blocked`.
- **Private windows** are never seen.
- **Keys:** it never knows which keys you press, only when the last input was.
- **Games stay untouched:** it asks Windows for a program's path, with the least
  access Windows offers. It never reads a game's memory, adds code to it or
  presses anything. If Windows refuses, the program counts as not a game.
- **The add-on's port** only answers on this PC, and only to the add-on's own
  key. Web pages are turned away.
- **Until it has your block list** from the assistant, it reports nothing.

## Try it without the assistant

You need [Python](https://www.python.org/downloads/windows/) 3.12 or newer, and
nothing else. Open a terminal in this folder:

```
py -m pc_watcher show
```

It prints each report and sends nothing. Firefox tabs are included once you've
run `setup` as below and installed the add-on. Start a game, switch between programs,
and watch `front` change. Press Ctrl+C to stop.

To see it talk to something, make up a key, give it to the watcher with `setup`
as below, and run this in a second terminal. It poses as the assistant and
prints what it gets:

```
py tools/fake_assistant.py --key YOUR_KEY
```

## Run it

1. In the assistant's folder, make a key for the watcher on this computer:
   `docker compose exec assistant python -m assistant.keys new watcher pc`
2. Give the watcher the assistant's address and that key:
   `py -m pc_watcher setup`. They're saved in `%LOCALAPPDATA%\pc-watcher`, which
   other accounts on the PC can't read. It also shows the key that the Firefox
   add-on needs.
3. Start it, and leave the window open: `py -m pc_watcher`
4. Once that works, stop it with Ctrl+C and have it start by itself when you
   sign in: `py -m pc_watcher autostart on`

The last step copies the watcher to `%LOCALAPPDATA%\pc-watcher` and starts it from
there, with no window. If you turned that on before December 24, stop the watcher and
do it once more, because it still starts from this folder.

A small starter keeps it running. If the watcher breaks, it's started again. If a new
version breaks three times within 10 minutes, the starter goes back to the one
before, and `starter.log` in the same folder says so.

**It updates itself** once your assistant hands out new versions. It asks once an
hour, and starts the new one when no game or video has been in front for 10 minutes.
It never fetches anything from GitHub or anywhere else.

An update is code that runs as you, so the watcher has to be sure that it's talking to
your assistant. If other people have accounts on this PC, give it the assistant's
`https://` address in `setup`, also when the assistant runs here. Without that, another
account could pose as the assistant while yours is off.

| To | Run |
|---|---|
| Stop it | `py -m pc_watcher stop` |
| Stop it starting by itself | `py -m pc_watcher autostart off` |
| See if it's having trouble | open `%LOCALAPPDATA%\pc-watcher\watcher.log` |

**On a second computer,** do the same there, with its own key, such as
`new watcher laptop`. Each computer keeps its own settings and its own key for the
Firefox add-on, so nothing is shared between them. Its address for the assistant
is the assistant PC's Tailscale one, starting with `https://`, and that name has to
be in `API_HOSTS` in the assistant's `.env`.

The log says when it can't reach the assistant. It never says what you were doing.

Games that aren't on Steam, programs to ignore, the block list and the timings
are the assistant's settings, not this program's. The watcher picks up a change
within about half a minute.

## Check it on your PC

GitHub's test machines can't show these. Run `py -m pc_watcher show` and look at
what it prints:

1. **A real game:** `front` says `game` with the right name, and the game and its
   anti-cheat don't complain.
2. **A controller:** play for a few minutes without the keyboard or mouse. `front`
   should stay `game`.
3. **YouTube on each screen:** `playing` lists `youtube.com`. `in_front` is `true`
   only when you've clicked on it last.
4. **YouTube while you type somewhere else:** `in_front` is `false`, and
   `idle_seconds` stays low.
5. **Paused, muted, in a private window:** `playing` is empty.
6. **Your real block list,** once the assistant has it: your bank shows up only as
   `blocked`.
7. **Sleep:** wake the PC with a game open. `since` starts again from now.

## Not a game

Steam sells tools, too. The best known ones are left out already: they're in
`STEAM_TOOLS` in [front.py](pc_watcher/front.py). For any other, add its file name,
such as `sometool.exe`, to `ignored_programs` in the assistant's settings. If one of
those tools should count after all, add it to `game_programs`.

## The block list

It's part of the assistant's settings:

- **Sites:** `mybank.com` also covers `login.mybank.com`. Without a dot, `mybank`
  covers any address with that part in it, such as `mybank.co.uk`.
- **Words** are looked for in titles and in page addresses, in any case.
- **Programs** go by file name, such as `outlook.exe`.

Put one site or program in each entry, such as `mybank.com` or a whole address
starting with `https://`. If an entry can't work, the watcher keeps
the last list that did, and its log says which entry it is.

A YouTube video with a blocked word in its title doesn't count as playing.

## Known gaps

- Only Firefox's tabs are seen. Other browsers count as `browser`, with no site.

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
