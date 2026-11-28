# Space Out: the full guide

The README is the short version. This page has the details on what Space Out shows, what it deletes, how its little server is locked down, and how to build it.

## What it shows

The main screen has your free space as a battery-style gauge, a stacked bar of what uses the disk, a tile per area, the five worst offenders and a list of quick wins. Opening a tile shows a drawer with every item in that area, its size, its age and how safe it is to remove.

Every full scan is saved, so the History view can chart used space by area over time and show what grew since the last scan and since the first one.

Docker, the browsers, Claude and OpenAI/Codex each get their own area that knows which parts are caches and which are your data. Browsers are quit, cleaned and reopened for you. The System area splits "System" into macOS itself, system files and the data macOS hides without Full Disk Access, and it has a shortcut to grant that access.

Uninstall lists an app together with the Library files that carry its exact bundle ID or name, and moves them all to the Trash at once. Leftover detection flags data whose app is gone, and it knows that some libraries are shared, such as Logic's sound library, which GarageBand also uses.

## What it will and won't delete

Every action asks first and is labeled **Safe**, **Re-downloads** or **Check first**. **Clear** empties a cache folder permanently, and **Trash** moves things to the Trash, where you can put them back. Your own files only ever go to the Trash.

Only paths found by the scanner can be cleaned, and a request naming any other path is refused. Deletes never leave your home folder, never follow symlinks out of it and never touch top-level folders such as Documents or Library. The server refuses to run with `sudo`.

Docker's "Remove unused volumes" destroys the data in those volumes. It is labeled and asks first, like everything else.

## Who can talk to it

The app runs a small server on your Mac, and it is closed off in layers. It listens on 127.0.0.1 only, so other machines can't reach it. Every request needs a secret key in a custom header, and the server checks the `Host` and `Origin` headers, so web pages you visit can't send it requests and DNS rebinding doesn't work. The dashboard can't be embedded in another page either.

The page itself contains no key. The app hands the key to its own window only, in the URL fragment (which is never sent over the network), and only after its own server has started. If you open the address in another browser, it shows "This window isn't connected".

The key is random and is made on the first run on each Mac account, so it is never part of the app or the zip. It lives in `~/.space_out/token`, which only you can read. A program already running as you could read it, but such a program could delete your files without Space Out anyway.

## Data

Scan history and the key are kept in `~/.space_out/`. Delete that folder to reset everything.

## Run from source

You need macOS and Python 3.9 or newer, and only the standard library is used.

```sh
python3 server.py              # opens the dashboard in your browser
python3 server.py --no-browser
```

You can also double-click `Space Out.command`. Set `SPACE_OUT_PORT` to use a port other than 8737, and stop it with **Quit** on the page or Ctrl+C.

## Build the app

```sh
./build_app.sh    # makes dist/Space Out.app and dist/Space Out.zip
```

This needs Apple's Command Line Tools (for `swiftc`) and a Python managed by `uv` to bundle (`uv python install 3.12`). Without that Python, the app is built without one and uses the Python installed on the Mac. The app is signed ad hoc, not with a registered Apple developer ID. `dist/` is not committed, so attach `Space Out.zip` to a GitHub release instead.

## Files

| File | What it is |
|---|---|
| `server.py` | The scanner, the clean-up actions and the local HTTP API |
| `index.html` | The whole interface (plain JavaScript and inline SVG, light and dark) |
| `macos/app.swift` | The app window, a web view around the dashboard that starts and stops the server |
| `build_app.sh` | Builds and signs the app ad hoc, and zips it |
| `test_safety.py` | Tests for the delete guards, uninstall matching and API access |
| `resume.md` | Developer notes on how the code is organized |

## Tests

```sh
python3 test_safety.py
```

The tests work in a temporary folder and against a throwaway server, so they touch nothing real.
