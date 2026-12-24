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

**The signed file** stays installed. Download
[pc-watcher-tabs.xpi](https://github.com/tealamore/pc-watcher/releases/latest/download/pc-watcher-tabs.xpi)
in Firefox and allow it to be installed. If Firefox only saves the file, open
`about:addons`, then the gear menu, then **Install Add-on From File**. For a newer
version, do the same again.

**The unsigned file** is for trying it out before you've set up signing. Firefox
removes it whenever it restarts.

1. Download
   [pc-watcher-tabs-unsigned.zip](https://github.com/tealamore/pc-watcher/releases/latest/download/pc-watcher-tabs-unsigned.zip).
   Don't unpack it.
2. Open `about:debugging` and choose **This Firefox**.
3. Choose **Load Temporary Add-on** and pick the file.

**Then give it its key,** once:

1. Run `py -m pc_watcher setup` and copy the add-on's key that it shows.
2. Open `about:addons`, then **PC watcher tabs**, then **Preferences**. Paste the
   key and press **Save**. It says "Connected." once the watcher answers.

It keeps the key when you load it again or install a newer version.

## One-time setup for signing

Ordinary Firefox only keeps add-ons that Mozilla has signed, even your own. Once
this is done, GitHub has every new version signed by itself. The add-on stays off
Mozilla's public site.

1. Sign in at Mozilla's [Developer Hub](https://addons.mozilla.org/developers/)
   and accept its agreement, if it asks. It may also want two-step sign-in.
2. On its [API keys page](https://addons.mozilla.org/en-US/developers/addon/api/key/),
   generate credentials. Leave the page open.
3. In another tab, open this repository's
   [secrets](https://github.com/tealamore/pc-watcher/settings/secrets/actions) and
   add two with **New repository secret**. Paste them there and nowhere else:
   - `AMO_JWT_ISSUER`: the JWT issuer
   - `AMO_JWT_SECRET`: the JWT secret
4. On the [release page of Actions](https://github.com/tealamore/pc-watcher/actions/workflows/addon-release.yml),
   choose **Run workflow**. That signs the newest build.

The run waits for about 10 minutes. Mozilla says that signing can take up to 24
hours, or longer if a person looks at the add-on. The run then ends without an
error, and Mozilla emails you when it's signed. Choose **Run workflow** again after
that, and the file appears. Until then, the link keeps leading to the last signed
version.

Mozilla gets this code, never your tabs. If the keys ever get out, revoke them on
Mozilla's page and add new ones here.

## Develop

```
node --test "addon/test/*.test.js"
python -m unittest discover -s addon/test -v
```

The first line tests the logic with a pretend Firefox. The second drives a real
one, and needs geckodriver. It also tests the release, with stand-ins for Mozilla
and GitHub. GitHub runs both for every change to the add-on.

`addon-release.yml` makes the files you download, after each merge that changes the
add-on. `tools/pack.py` packs it, and gives each build its own version, because
Mozilla signs a version only once. `tools/sign.py` has it signed, and checks that
what comes back is exactly what was sent. Only that step sees the Mozilla keys, and
only on `main`.
