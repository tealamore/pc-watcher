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

## Try it now, without signing

You need Firefox 142 or newer, and the watcher.

1. Run `py -m pc_watcher setup` and copy the add-on's key that it shows.
2. In Firefox, open `about:debugging#/runtime/this-firefox`.
3. Choose **Load Temporary Add-on** and pick `manifest.json` in this folder.
4. Open `about:addons`, then **PC watcher tabs**, then **Preferences**. Paste the
   key and press **Save**. It says "Connected." once the watcher answers.

Firefox drops a temporary add-on when it closes. After a restart, do steps 2 and
3 again. It still has the key.

## Keep it for good

Ordinary Firefox only keeps add-ons that Mozilla has signed, even your own. You
need a Mozilla account, and only you can accept Mozilla's agreement.

1. In the main folder, pack the add-on:

   ```
   git archive --format=zip -o pc-watcher-tabs.zip HEAD:addon manifest.json filter.js background.js options.html options.css options.js
   ```

2. Go to Mozilla's [Add-on Developer Hub](https://addons.mozilla.org/developers/),
   and choose **Submit a New Add-on**.
3. Choose **On your own**. That keeps it off Mozilla's public site.
4. Upload `pc-watcher-tabs.zip`. For the platform, choose Firefox and not Android.
5. When it asks about source code, answer **No**, because nothing in it is
   minified or generated.
6. Wait for the email that says it's signed, and download the `.xpi` file.
7. In `about:addons`, open the gear menu, choose **Install Add-on From File** and
   pick the `.xpi` file.

Mozilla gets this code, never your tabs. For a later version, raise `version` in
`manifest.json` first.

## Develop

```
node --test "addon/test/*.test.js"
python -m unittest discover -s addon/test -v
```

The first line tests the logic with a pretend Firefox. The second drives a real
one, and needs geckodriver. GitHub runs both for every change to the add-on.
