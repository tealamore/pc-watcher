# PC watcher tabs

A small Firefox add-on that tells the watcher on your PC which tabs are open, so
it can tell watching YouTube from having it on in the background.

## What it sends, and to whom

It sends one list to the watcher, on this PC only: at most once a second when
something changes, and every 30 seconds. For each tab, the list has the page's
address and title, whether it's in front, and whether it's making sound. The
watcher finds the site and lets go of the rest.

- **Private windows:** Firefox keeps the add-on out of them, and you can't switch
  that on by mistake. The add-on skips them too.
- **Blocked sites and words:** only "blocked" is sent, with no address or title.
  Until it has your block list, it sends nothing.
- **Addresses** lose everything after a `?` or `#`, and any name or password.
- **Files and Firefox's own pages** are sent with no address or title.
- **From there on,** the watcher tells your assistant only which video sites are
  playing, and whether one is in front of you.
- **Nowhere else:** its rules let it connect only to `127.0.0.1`, port 8421.

When you install it, Firefox says that it collects "browsing activity". That's
because Firefox counts sending tabs to another program as collecting, even on
the same PC.

It trusts whatever answers on that port. A program already running on your PC could
take the port before the watcher does, and get the key and the tabs. If the add-on
says "Connected." while the watcher is off, change the key and look for that program.

What it asks Firefox for: `tabs` to see addresses and titles, `storage` to keep
its key, and `http://127.0.0.1/*` to reach the watcher. Firefox can't limit that
last one to a single port, so the add-on limits itself.

## Install it

You need Firefox 142 or newer, and the watcher.

1. Download
   [pc-watcher-tabs-unsigned.zip](https://github.com/tealamore/pc-watcher/releases/latest/download/pc-watcher-tabs-unsigned.zip).
   Don't unpack it.
2. In Firefox, open `about:debugging` and choose **This Firefox**.
3. Choose **Load Temporary Add-on** and pick the file.

Firefox removes it whenever it restarts. Then do steps 2 and 3 again.

**Then give it its key,** once:

1. Run `py -m pc_watcher setup` and copy the add-on's key that it shows.
2. Open `about:addons`, then **PC watcher tabs**, then **Preferences**. Paste the
   key and press **Save**. It says "Connected." once the watcher answers.

It keeps the key when you load it again or install a newer version.

**Don't have Mozilla sign it yet.** Ordinary Firefox only keeps add-ons that Mozilla
has signed, so this one will be. But the first signed version has to know where to
find its updates, because Firefox can't learn that later. That address comes first.

## Develop

```
node --test "addon/test/*.test.js"
python -m unittest discover -s addon/test -v
```

The first line tests the logic with a pretend Firefox. The second drives a real
one, and needs geckodriver. GitHub runs both for every change to the add-on, and
again on `main`. If they pass there, it packs the add-on with `tools/pack.py` and
makes a release of it. Each build gets a higher version than the last.
