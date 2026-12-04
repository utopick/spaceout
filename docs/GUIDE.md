# Space Out: the full guide

The README is the short version. This guide explains what each part of Space Out shows, how to free space with it step by step, what it will and won't delete, how its little server is locked down, and how to run, build and test it.

## Contents

1. [How it fits together](#how-it-fits-together)
2. [Free space, step by step](#free-space-step-by-step)
3. [The areas](#the-areas)
4. [What it will and won't delete](#what-it-will-and-wont-delete)
5. [How a scan works](#how-a-scan-works)
6. [Who can talk to it](#who-can-talk-to-it)
7. [When something goes wrong](#when-something-goes-wrong)
8. [Run from source, build and test](#run-from-source-build-and-test)

## How it fits together

![How Space Out works: the app window starts server.py on 127.0.0.1 and shows the dashboard, the page calls the server with a key, and the server scans and cleans the disk and keeps history and the key in ~/.space_out](diagrams/spaceout-how-it-works.svg)

Space Out has three parts. `Space Out.app` is a small native window. When it opens, it starts `server.py`, a Python program that only listens on your own Mac (127.0.0.1). The window then shows `index.html`, the dashboard, which asks the server for the scan results and sends it your clean-up requests. The server is the only part that reads the disk or deletes anything, and it keeps your scan history and its key in `~/.space_out`.

You can also run the server on its own with Python, and then the dashboard opens in your browser instead of the app window (see [Run from source](#run-from-source-build-and-test)).

## Free space, step by step

1. **Open Space Out and wait for the first scan.** It starts by itself, and the tiles fill in one by one as each area finishes.
2. **Start with Quick wins.** The list on the right of the overview holds the biggest things that rebuild or re-download by themselves, such as app caches, developer caches and Docker's build cache. Press **Clean** on a row, read the dialog, and confirm. When it finishes, a message confirms it and says how much space came back.
3. **Look at "Easy to reclaim".** Its **See items** button opens the full list of those caches, including the smaller ones that didn't make it into Quick wins.
4. **Open the big tiles.** Click a tile to open its drawer, which lists every item in that area with its size, its age and a safety label. The buttons on each row are **Finder** (show it), **Clear** (empty a cache folder) and **Trash** (move it to the Trash). Some areas also have their own clean-up buttons at the top of the drawer, such as Docker's.
5. **Remove apps you don't use.** In **Apps & app data**, **Uninstall** moves an app to the Trash together with the Library files that belong to it. It shows you the list first.
6. **Check the leftovers.** The **Leftovers from removed apps** tile lists data whose app is no longer installed. "No app found" is a strong guess and "Possibly unused" is a weaker one, so open those in Finder before you trash them.
7. **Empty the Trash.** Anything moved to the Trash still uses space until the Trash is emptied. The **Trash** tile has an **Empty Trash** button, and it asks first because that step can't be undone.
8. **Come back later.** Every full scan is saved, so the next time the tiles show what grew since the last scan, and **History** shows the trend over weeks.

Browsers and the Claude app keep their caches open while they run. When a clean needs one of them closed, Space Out asks, then quits the app, cleans, and opens it again. If a browser isn't set to reopen its tabs, Space Out brings the dashboard back in it so you don't lose your place.

## The areas

Every tile on the overview is one area. The first column is the tile's name, and the last says what Space Out can do there.

| Area | What it covers | What you can do |
|---|---|---|
| Docker | Images, containers, volumes and build cache | Clear build cache (safe), remove unused images (they download again), remove stopped containers or unused volumes (check first, these hold data) |
| Claude | The Claude desktop app's data | Clear its app caches, and `vm_bundles` (its sandbox VM, several GB that download again); the app is quit and reopened |
| OpenAI | ChatGPT and Codex data | Mostly look-only |
| Browsers | Caches and site data of Brave, Chrome, Edge and Arc | Clear disk caches (safe, rebuilt as you browse); history, bookmarks and passwords are never touched |
| App caches | `~/Library/Caches` | Clear all app caches at once, or one by one; macOS's own caches are left alone |
| Developer caches | npm, pip, uv, Homebrew, Yarn, pnpm, Playwright, Hugging Face, Xcode, Gradle, Cargo, Go, CocoaPods | Clear the safe ones at once; Hugging Face models are marked "check first" because they are large downloads |
| Documents | `~/Documents` | Trash items by hand after checking them |
| Downloads | `~/Downloads` | Trash old installers (`.dmg`, `.pkg`) at once, or anything else by hand |
| Media | Movies, Music and Pictures | Trash loose files; Photos and Music libraries are managed from their own apps |
| Apps & app data | Installed apps, their data, sound libraries | Uninstall an app with its files; most data here is cleaned from inside each app |
| Rest of home folder | Desktop, projects and hidden folders | Look and trash by hand |
| Temporary files | `/private/tmp` and your own macOS temp folder, which are only emptied when the Mac restarts, such as old test browser profiles and Claude Code's session folders | Clear what you own and nothing is using |
| Trash | What you already deleted | Empty the Trash |
| System & other | macOS itself, swap and data macOS hides | Open the Full Disk Access settings, and thin Time Machine's local snapshots when there are any |
| Big files (>1 GB) | Single huge files anywhere in your home | A shortcut to the biggest files; they also count in the other tiles |
| Leftovers from removed apps | Data whose app isn't installed anymore | Trash it after checking it in Finder |

**System & other** is worked out by subtraction. It is the disk's used space minus everything the other areas measured, so it includes macOS, swap and every folder macOS keeps hidden from apps without Full Disk Access (Mail, Messages, Photos, Safari and iCloud). The drawer shows that hidden part as "Not measurable from here", and granting Full Disk Access makes it shrink.

**Big files** and **Leftovers** are shortcuts, not real areas. Their files are also counted in the other tiles, so they are left out of the disk totals.

## What it will and won't delete

![What happens when you press Clean: the request must name an item from the last scan, apps using it are quit and reopened, the path is checked, then caches are cleared or files moved to the Trash, and the area is rescanned](diagrams/spaceout-clean.svg)

Every action asks first and carries one of three labels. **Safe** means the files rebuild by themselves, **Re-downloads** means they come back but cost a download, and **Check first** means it could be your own data, so look before you confirm.

There are only two ways Space Out removes something. **Clear** empties a cache folder permanently but keeps the folder itself; it is only offered for caches. **Trash** moves things to the Trash through Finder, so you can put them back until the Trash is emptied. Your own files only ever go to the Trash.

Every request passes these checks on the server, whatever the page sends:

- **Only what the scan found.** The page can't name a path of its own. It names an item from the server's last scan, or one of an area's own actions, and anything else is refused with "Rescan first".
- **Inside your home folder, or yours in a temp folder.** Before anything is cleared or trashed, the server resolves the real path (so a symlink can't point it somewhere else) and refuses anything outside your home folder. The one exception is the Temporary files area: there it also accepts something inside `/private/tmp` or your own macOS temp folder, but only when you own it, when both the path and the place it really leads to are inside that temp folder, and never the temp folder itself. Anything a running program names on its command line, or that changed in the last hour, is shown without a Clear button, because it may still be in use.
- **Never a top folder.** Your home folder itself, `Library`, `Library/Caches`, `Library/Application Support`, Documents, Downloads, Desktop, Movies, Music, Pictures and `.Trash` are refused, and so are `/` and `/Applications`.
- **Not as root.** The server refuses to start with `sudo`, because it would then clean root's files instead of yours.

The one thing that leaves your home folder is **Uninstall**, which moves the app itself from `/Applications` or `~/Applications` to the Trash. It only accepts an app the scan found there, refuses Apple's own apps and apps that are open, and works out the app's related files again on the server instead of trusting the list the page shows. Files of that app outside your home, in `/Library`, are only listed, because removing them needs your password; delete those in Finder if you want.

Docker's actions run Docker's own prune commands. "Remove unused volumes" destroys the data in those volumes, which is why it is labeled **Check first**.

## How a scan works

![How a scan works: fourteen scanners run at once and store one result per area, a snapshot adds System and Leftovers, the page asks for it every 1.5 seconds while scanning, and each full scan is saved to history.json](diagrams/spaceout-scan.svg)

A full scan starts fourteen scanners at once, one per area, and each one stores its result as soon as it finishes. That is why the tiles fill in one at a time. A scanner that fails shows a warning on its tile instead of stopping the others.

The page doesn't get those results directly. It asks for a snapshot, which adds two things computed at that moment: the **System** remainder (used space minus everything measured) and the **Leftovers** shortcut, built from the apps and caches whose owner couldn't be found and that are at least 50 MB. While a scan runs, the page asks every 1.5 seconds.

When a full scan finishes, Space Out saves the free space, the used space and each area's size to `~/.space_out/history.json`, keeping the last 300 scans. History and the ▲ chips on the tiles come from that file. After a clean-up only the areas involved are scanned again, so those don't add a history entry.

To decide whether a folder belongs to an installed app, Space Out builds an index of your apps (the Applications folders, Spotlight, audio plug-ins, Homebrew and the tools on your `PATH`). A folder named with a bundle ID matches that app, and a folder named like an app matches it by name. Folders touched in the last 14 days are never called orphans, and shared libraries such as Logic's sounds, which GarageBand and MainStage also use, are recognized.

## Who can talk to it

![How the key reaches the page: the app starts server.py, which makes or reads the key and says READY; the app then reads the key and loads the page with it in the URL, and the page sends it with every request](diagrams/spaceout-key.svg)

The server can delete files, so it only listens to its own window. It is closed off in layers:

- **Other machines** can't reach it, because it listens on 127.0.0.1 only.
- **Web pages you visit** can't use it. Every request needs a secret key in an `X-Token` header, which another site can neither read nor send, and the server checks the `Host` and `Origin` headers, which blocks cross-site requests and DNS rebinding. The dashboard also refuses to be embedded in another page.
- **Other programs and users on the same Mac** don't get the key from the page, because the page itself contains none. Opening the address in another browser shows "This window isn't connected".

The key is random and is made on the first run on each Mac account, so it is never part of the app or the zip. It lives in `~/.space_out/token`, which only you can read. The app reads it and hands it to its window in the URL fragment (`#k=`), which is never sent over the network, and only after its own server has printed READY, so a program squatting on the port can't collect it. When you run the server from a terminal, it opens your browser through a private file in `~/.space_out`, so the key never shows up in the list of running commands.

A program already running as you could read the key, but such a program could delete your files without Space Out anyway.

## When something goes wrong

**macOS won't open the app.** It isn't signed by a registered Apple developer, so the first launch is blocked. Open it once, dismiss the warning, then press **Open Anyway** in System Settings › Privacy & Security. On macOS 14 and older, right-click the app and choose Open.

**"Space Out couldn't start".** The app needs Python 3. The release carries its own for Apple silicon, so this mostly happens on an Intel Mac; install Python 3 there and open the app again.

**System & other is huge.** Most of it is data macOS hides from apps. Give Space Out Full Disk Access (the System drawer has a button for it), then quit and reopen it.

**The free space didn't change after a Docker clean.** Docker keeps everything in one disk image, and it gives space back to macOS gradually. Space Out waits up to 20 seconds and then reports what it saw, so check again a minute later.

**The free space didn't change after moving things to the Trash.** Trashed files still use space until you empty the Trash.

**"didn't quit (maybe a 'Quit with tabs open?' prompt)".** The browser asked a question before quitting. Close it yourself, then press Clean again.

**"This window isn't connected".** The dashboard was opened without its key, for example by typing the address into a browser. Open Space Out from the app, or from `python3 server.py`, which opens a connected window.

**"Space Out already seems to be running".** Another copy is already using the port. The app shows that copy, and from a terminal you can set `SPACE_OUT_PORT` to run a second one.

**Starting over.** Quit Space Out and delete `~/.space_out`. That removes the history and the key, and a new key is made on the next run.

## Run from source, build and test

You need macOS and Python 3.9 or newer, and only the standard library is used.

```sh
python3 server.py              # opens the dashboard in your browser
python3 server.py --no-browser
```

You can also double-click `Space Out.command`. Set `SPACE_OUT_PORT` to use a port other than 8737, and stop it with **Quit** on the page or Ctrl+C.

To build the app:

```sh
./build_app.sh    # makes dist/Space Out.app and dist/Space Out.zip
```

This needs Apple's Command Line Tools (for `swiftc`) and a Python managed by `uv` to bundle (`uv python install 3.12`). Without that Python, the app is built without one and uses the Python installed on the Mac. The app is signed ad hoc, not with a registered Apple developer ID. `dist/` is not committed, so attach `Space Out.zip` to a GitHub release instead.

To run the tests:

```sh
python3 test_safety.py
```

The tests work in a temporary folder and against a throwaway server, so they touch nothing real. They cover the delete guards, the uninstall matching and who may call the server.

| File | What it is |
|---|---|
| `server.py` | The scanners, the clean-up actions and the local HTTP API |
| `index.html` | The whole interface (plain JavaScript and inline SVG, light and dark) |
| `macos/app.swift` | The app window, a web view around the dashboard that starts and stops the server |
| `build_app.sh` | Builds and signs the app ad hoc, and zips it |
| `test_safety.py` | Tests for the delete guards, uninstall matching and API access |
| `docs/diagrams/` | The diagrams in this guide, each as an editable HTML file and the SVG exported from it |
| `resume.md` | Developer notes on how the code is organized |
