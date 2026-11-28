# Space Out: resume notes

A local macOS disk-usage dashboard and cleaner. Last worked on 2026-11-09.

## How to run
- Double-click `Space Out.command` (or `python3 server.py`). The dashboard opens at http://127.0.0.1:8737.
- `python3 server.py --no-browser` starts it without opening a tab. Set `SPACE_OUT_PORT` to change the port.
- To stop it: close the Terminal window, or `kill $(lsof -ti tcp:8737)`.
- Only the Python standard library is used. No dependencies, no build step.

## Files
| File | What it is |
|---|---|
| `server.py` | HTTP server, scanners, ownership detection, clean-up actions (single file) |
| `index.html` | Whole UI: vanilla JS + inline SVG, light/dark. `__TOKEN__` is replaced when the page is served |
| `Space Out.command` | Double-click launcher |
| `build_app.sh` | Builds `dist/Space Out.app` (native window + bundled Python + the two files above) and a zip of it |
| `macos/app.swift` | The app window: a WKWebView around the dashboard; starts the server and stops it on quit |
| `macos/icon.svg`, `macos/icon.icns` | App icon (the .icns is rendered from the .svg) |
| `test_safety.py` | Checks the delete guards and the uninstall matching |
| `~/.space_out/history.json` | One snapshot per full scan (free space + size per category), used for the trend chart and the "+X GB since last scan" chips |
| `~/.space_out/token` | Persistent API token (0600). It stays the same across restarts so open tabs keep working |

## Architecture (server.py)
- **Scanners**: the `SCANNERS` dict maps a category id to a function returning a `category()` dict with `size`, `items`, `actions`, `roots`, `note`, `warning`. They all run in parallel threads (`scan_all`). One category can be rescanned on its own with `scan_one`.
  - Categories: docker, claude, browsers, documents, downloads, caches, dev, apps, home, media, trash, system, large.
  - `large` and `leftovers` are *overlay* categories, not counted in the disk totals.
  - `leftovers` is built on the fly in `snapshot()` from the apps and caches items whose owner is orphan/maybe and that are at least 50 MB.
  - `system` size = used space − everything else measured. Its items come from `diskutil apfs list -plist` (System/Preboot/Recovery/VM volumes), `/private/var` and `/Library` leftovers, plus a "Not measurable from here" remainder line.
- **Item**: `{path, name, size, action: clear|trash|none, risk: safe|regenerates|careful, note, quit, mtime, owner?, child?}`.
  - `clear` = delete the folder's contents permanently (`clear_contents`).
  - `trash` = Finder AppleScript, so it's reversible.
- **Ownership detection** (`app_index`, `owner_of`, `child_owner`, `annotate_owners`):
  - The index covers apps found in /Applications, ~/Applications, /System/Applications and Spotlight (skipping apps inside Library folders), plus audio plug-ins, `brew list` and `shutil.which`.
  - Matching rules:
    - A bundle-ID folder matches an app by its bundle ID or a prefix of it.
    - A name folder matches when the folder name is a prefix or substring of an app name, never the other way round.
    - Failing that, it can match by developer (vendor token).
  - `SHARED_LIBS` covers the Logic/GarageBand/MainStage family. `SYSTEM_NAMES` is the list of macOS folders.
  - All-lowercase names are rated "maybe" (they're probably CLI or Python tool data).
  - Folders modified in the last 14 days are downgraded from orphan to maybe.
  - Vendor folders of 1 GB or more get a per-product check one level down.
- **Actions** (`do_action`): validated against the last scan's items/actions; arbitrary paths from the client are never trusted. `check_path` refuses top-level folders and anything outside HOME or /Applications.
  - Docker: `builder prune -af`, `image prune -af`, `container prune -f`, `volume prune -af`.
  - Also: caches_all, dev_safe, downloads_installers, trash_empty, snapshots_thin.
  - `do_action_measured` measures freed space. For Docker it waits up to 20 s, because the disk image shrinks lazily.
- **Quit-then-clean** (`quit_clean_reopen`): runs in a background thread because the dashboard may be open in the browser being quit.
  - It quits the app, cleans, then reopens the app (with the dashboard URL if the browser doesn't restore tabs).
  - The result goes into `STATE["last_result"]`. The page shows it once, using localStorage keys `so_pending` / `so_seen`.
- **Docker images**: Docker's own "reclaimable" figure is wrong with the containerd image store, so the scanner works out unused images itself (`docker inspect` on every container compared with `docker image ls`). Each image row says which container uses it.
- **Security** (see `Handler._authed`):
  - Binds to 127.0.0.1 only; checks `Host` and `Origin`; every API call (GET state too) needs `X-Token`.
  - The page contains no key. It gets it once through the URL fragment (`#k=`) and keeps it in localStorage.
  - `macos/app.swift` hands the key over only after the server prints `READY`. In browser mode `main()` writes a 0600 `~/.space_out/open.html` that redirects with the key, so it never appears in a command line.
  - `/api/reveal` accepts any existing absolute path, since it only opens Finder.

## UI (index.html)
- **Top row**: free-space tile with a status chip, "easy to reclaim" total, and the free-space trend (sparkline with hover).
- **Stacked bar of the disk**: the 8 categorical slots are docker, claude, browsers, documents, downloads, caches, dev and apps. Everything else is grouped into one grey "Other".
- **Quick wins**: up to 7 non-careful actions/items, biggest first.
- **"Stop it from coming back"** tips panel.
- **Category cards**: opening one shows a drawer with a table (owner badge, size bar, age, safety badge, Finder/Clear/Trash buttons). `#<catid>` in the URL opens that drawer directly.
- **Details**:
  - The drawer only re-renders when its data changes (`_drawerSig`), so a poll can't swallow a click.
  - A 403 reloads the page.
  - Palette from the dataviz skill. Status colours always come with an icon and a label.

## Personal notes
Machine-specific findings (what's on *this* disk) live in `resume.local.md`, which git ignores.

## Not yet verified
- A real Brave quit → clean → reopen run. Only the background plumbing was tested, with an app that isn't installed.
- The Claude-desktop clean path (`quit: "Claude"`) and Empty Trash through Finder.
- `tmutil thinlocalsnapshots` (there are no local snapshots right now).

## Ideas / TODO
- Optional admin delete for /Library leftovers (AppleScript `do shell script … with administrator privileges`).
- Detect "unused apps" (app last opened more than a year ago) as their own category, using the `last_used` data that's already collected.
- Weekly reminder (launchd agent or a notification) to open Space Out.
- Docker: per-project view (group by compose project label) with a "compose down + prune" action. Also offer to compact Docker.raw.
- Brave/Chrome: per-site storage breakdown inside "File System" / IndexedDB (folders are named by origin hash, so this needs a mapping).
- Make the ownership matcher's false positives configurable (an "ignore this folder" list stored in ~/.space_out).
