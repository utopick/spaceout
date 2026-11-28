# Space Out

A disk-usage dashboard and cleaner for macOS. It shows where your space went (Docker, browser caches, app data, developer caches, leftovers from uninstalled apps, the Trash) and lets you get it back from one window.

Everything runs on your Mac. No account, no network, no telemetry.

![The overview: free space, what uses the disk, worst offenders, an area per tile, and quick wins](docs/overview.png)

| | |
|---|---|
| ![Pie chart of the whole disk](docs/pie.png) | ![History: used space by area across scans](docs/history.png) |
| ![An area's drawer, with Uninstall and leftover detection](docs/drawer.png) | ![An area as a pie chart](docs/drawer-pie.png) |

The screenshots use made-up data.

## What it does

- **One screen for the whole disk**: free space with a battery-style gauge, a stacked bar of what uses the disk, a tile per area, the five worst offenders, and the quick wins.
- **Easy to reclaim**: one list of everything that rebuilds or re-downloads by itself, each with its own Clean button.
- **History**: every scan is saved. The History view charts used space by area over time and shows what grew since the last scan and since the first one.
- **Uninstall with the clutter**: pick an app and it lists the app plus the Library files carrying its exact bundle ID or name, then moves them all to the Trash together.
- **Leftover detection**: flags data whose app isn't installed anymore. It knows about shared libraries such as Logic/GarageBand.
- **Docker, browsers, Claude, OpenAI/Codex**: dedicated areas that know which parts are caches and which are your data. Browsers are quit, cleaned and reopened.
- **System, explained**: splits "System" into macOS itself, system files, and the data macOS hides without Full Disk Access, with a shortcut to grant it.

## Install

Download `Space Out.zip` from the releases page, unzip it, and drag `Space Out.app` to Applications.

- The app carries its own Python, so there is nothing else to install. It is built for Apple silicon; on an Intel Mac it needs `python3` installed.
- The app is not signed by a registered Apple developer, so macOS blocks the first launch. Open it once, dismiss the warning, then press **Open Anyway** in System Settings › Privacy & Security. (On macOS 14 and older, right-click › Open is enough.)
- macOS will ask to let it control Finder (used for the Trash) and to read Documents, Downloads and Desktop.
- For complete numbers, give it **Full Disk Access** (the System area has a button for that). Without it, Mail, Messages, Photos and similar folders can't be measured.

## Run from source

Requires macOS and Python 3.9+. Only the standard library is used.

```sh
python3 server.py            # opens the dashboard in your browser
python3 server.py --no-browser
```

Or double-click `Space Out.command`. Set `SPACE_OUT_PORT` to use a port other than 8737. Stop it with **Quit** on the page or Ctrl+C.

## Build the app

```sh
./build_app.sh    # makes dist/Space Out.app and dist/Space Out.zip
```

Needs Apple's Command Line Tools (for `swiftc`) and a `uv`-managed Python to bundle (`uv python install 3.12`). Without one, the app is built without Python and uses the one installed on the Mac.

| File | What it is |
|---|---|
| `server.py` | The scanner, the clean-up actions and the local HTTP API |
| `index.html` | The whole interface (plain JavaScript and inline SVG, light and dark) |
| `macos/app.swift` | The app window: a web view around the dashboard that starts and stops the server |
| `build_app.sh` | Builds and ad-hoc signs the app, and zips it |
| `test_safety.py` | Tests for the delete guards, uninstall matching and API access |

## What it will and won't delete

- Every action asks first and is labeled **Safe**, **Re-downloads** or **Check first**.
- **Clear** deletes a cache folder's contents permanently. **Trash** moves things to the Trash, where you can put them back. Your own files only ever go to the Trash.
- Only paths found by the scanner can be cleaned. Requests naming any other path are refused.
- Deletes never leave your home folder, never follow symlinks out of it, and never touch top-level folders such as Documents or Library.
- It refuses to run with `sudo`.
- Docker's "Remove unused volumes" destroys the data in those volumes. It is labeled and asks, like everything else.

## Who can talk to it

The app runs a small server on your Mac. Access to it is closed off in layers:

- **Other machines**: it listens on 127.0.0.1 only.
- **Web pages you visit**: every request needs a secret key in a custom header, and the server checks the `Host` and `Origin` headers, which blocks cross-site requests and DNS rebinding. The dashboard can't be embedded in another page.
- **Other programs and users on the same Mac**: the page itself contains no key. The app hands the key to its own window only (in the URL fragment, which is never sent over the network), and only after its own server has started. Opening the address in another browser shows "This window isn't connected".

The key is random, made on the first run on each Mac account, and never part of the app or the zip. It lives in `~/.space_out/token`, readable only by you. A program already running as you could read it, but such a program can delete your files without Space Out.

## Data

Scan history and the key are stored in `~/.space_out/`. Delete that folder to reset.

## Tests

```sh
python3 test_safety.py
```

Works in a temporary folder and against a throwaway server; it touches nothing real.

## Disclaimer

Deleting files is deleting files. Read the confirmation dialogs.
