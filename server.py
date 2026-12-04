#!/usr/bin/env python3
"""Space Out - a local disk-usage dashboard and cleaner for macOS.

Runs a tiny web server on 127.0.0.1 and opens the dashboard in your browser.
Nothing leaves your machine. Only paths that the scanner itself discovered can
be cleaned, and every destructive action needs a confirmation in the UI.
"""
import calendar
import http.server
import json
import os
import plistlib
import re
import secrets
import shutil
import socketserver
import subprocess
import sys
import threading
import time
import webbrowser

HOME = os.path.expanduser("~")
PORT = int(os.environ.get("SPACE_OUT_PORT", "8737"))


def load_token():
    """Same key across restarts, so an open tab keeps working."""
    path = os.path.join(os.path.expanduser("~"), ".space_out", "token")
    try:
        with open(path) as f:
            t = f.read().strip()
        if len(t) >= 32:
            return t
    except OSError:
        pass
    t = secrets.token_hex(16)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(t)
    return t


TOKEN = load_token()
APP_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(HOME, ".space_out")
HISTORY_FILE = os.path.join(DATA_DIR, "history.json")
GB = 1000 ** 3


def H(*parts):
    return os.path.join(HOME, *parts)


# --------------------------------------------------------------------------- helpers

def run(cmd, timeout=120):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except Exception as e:  # noqa
        class R:
            returncode = 1
            stdout = ""
            stderr = str(e)
        return R()


def du_total(path, ignore=None):
    if not os.path.lexists(path):
        return 0
    r = run(["du", "-sk"] + (["-I", ignore] if ignore else []) + [path], timeout=1800)
    if "%s: Operation not permitted" % path.rstrip("/") in (r.stderr or ""):
        return None  # the folder itself is unreadable
    for line in r.stdout.splitlines():
        kb = line.split("\t", 1)[0].strip()
        if kb.isdigit():
            return int(kb) * 1024
    return None  # unreadable (e.g. no Full Disk Access)


def du_children(path):
    """Return (total_bytes, [(child_path, bytes), ...]) using one du pass."""
    if not os.path.isdir(path):
        return 0, []
    r = run(["du", "-k", "-d", "1", path], timeout=1800)
    total, kids = 0, []
    root = path.rstrip("/")
    for line in r.stdout.splitlines():
        kb, _, fp = line.partition("\t")
        if not kb.strip().isdigit():
            continue
        b = int(kb) * 1024
        if fp.rstrip("/") == root:
            total = b
        else:
            kids.append((fp, b))
    kids.sort(key=lambda x: -x[1])
    return total, kids


def fmt(b):
    if b is None:
        return "?"
    for unit, div in (("TB", 1000 ** 4), ("GB", GB), ("MB", 1000 ** 2), ("KB", 1000)):
        if b >= div:
            return "%.1f %s" % (b / div, unit)
    return "%d B" % b


def parse_docker_size(s):
    m = re.match(r"\s*([\d.]+)\s*([kKMGT]?B)", s or "")
    if not m:
        return 0
    mult = {"B": 1, "kB": 1e3, "KB": 1e3, "MB": 1e6, "GB": 1e9, "TB": 1e12}[m.group(2)]
    return int(float(m.group(1)) * mult)


def app_running(name):
    return run(["pgrep", "-x", name], timeout=5).returncode == 0


def disk():
    st = os.statvfs(HOME)
    total = st.f_blocks * st.f_frsize
    free = st.f_bavail * st.f_frsize
    return {"total": total, "free": free, "used": total - free}


def item(path, size, action="none", risk=None, note=None, quit=None, name=None):
    d = {
        "path": path,
        "name": name or (os.path.basename(path.rstrip("/")) if path else ""),
        "size": size,
        "action": action,
        "risk": risk,
        "note": note,
        "quit": quit,
    }
    if path and os.path.lexists(path):
        try:
            d["mtime"] = os.lstat(path).st_mtime
        except OSError:
            pass
    return d


def category(cid, name, blurb):
    return {"id": cid, "name": name, "blurb": blurb, "size": 0, "items": [],
            "actions": [], "warning": None, "note": None, "roots": [],
            "overlay": False}


# --------------------------------------------------------------------------- scanners

BROWSERS = [
    # label, process name, App Support subdir, Caches subdir
    ("Brave", "Brave Browser", "BraveSoftware/Brave-Browser", "BraveSoftware/Brave-Browser"),
    ("Chrome", "Google Chrome", "Google/Chrome", "Google/Chrome"),
    ("Edge", "Microsoft Edge", "Microsoft Edge", "Microsoft Edge"),
    ("Arc", "Arc", "Arc/User Data", "Arc"),
]
BROWSER_PARTS = [
    # subpath inside a profile, label, risk, note
    ("Cache", "Cache", "safe", "Web page cache. Rebuilt as you browse."),
    ("Code Cache", "Code cache", "safe", "Compiled scripts. Rebuilt automatically."),
    ("GPUCache", "GPU cache", "safe", "Rebuilt automatically."),
    ("Service Worker/CacheStorage", "Service-worker cache", "regenerates",
     "Offline caches of websites/PWAs. Sites re-download what they need."),
    ("File System", "Site file storage", "careful",
     "Data saved by websites (web apps, offline files, some games). Sites may lose offline data."),
    ("IndexedDB", "Site databases", "careful",
     "Website databases. Can log you out of sites or lose offline data."),
]

DEV_TOOLS = [
    # label, path, risk, note
    ("npm cache", H(".npm/_cacache"), "safe", "Downloaded npm packages. Re-fetched when needed."),
    ("pip cache", H("Library/Caches/pip"), "safe", "Downloaded Python wheels."),
    ("Homebrew downloads", H("Library/Caches/Homebrew"), "safe", "Old bottles & installers."),
    ("uv cache", H(".cache/uv"), "safe", "Python packages cached by uv."),
    ("Yarn cache", H("Library/Caches/Yarn"), "safe", "Downloaded Yarn packages."),
    ("pnpm store", H("Library/pnpm/store"), "regenerates", "Shared pnpm package store."),
    ("Playwright browsers", H("Library/Caches/ms-playwright"), "regenerates",
     "Test browsers. Reinstall with `npx playwright install`."),
    ("Hugging Face models", H(".cache/huggingface"), "careful",
     "Downloaded AI models/datasets. Large re-downloads."),
    ("Codex runtimes", H(".cache/codex-runtimes"), "regenerates", "Re-downloaded by Codex when needed."),
    ("Xcode DerivedData", H("Library/Developer/Xcode/DerivedData"), "safe", "Build products."),
    ("iOS Simulators", H("Library/Developer/CoreSimulator/Caches"), "safe", "Simulator caches."),
    ("Gradle caches", H(".gradle/caches"), "safe", "Re-downloaded on next build."),
    ("Cargo registry", H(".cargo/registry"), "safe", "Re-downloaded on next build."),
    ("Go module cache", H("go/pkg/mod"), "safe", "Re-downloaded on next build."),
    ("CocoaPods cache", H("Library/Caches/CocoaPods"), "safe", "Re-downloaded on next install."),
]
DEV_CACHE_NAMES = {"pip", "Homebrew", "Yarn", "ms-playwright", "CocoaPods"}
CACHE_EXCLUDE = DEV_CACHE_NAMES | {"BraveSoftware", "Microsoft Edge", "Arc"}


def scan_docker():
    c = category("docker", "Docker", "Images, containers, volumes and build cache")
    root = H("Library/Containers/com.docker.docker")
    c["roots"] = [root] if os.path.exists(root) else []
    c["size"] = du_total(root) or 0
    if not shutil.which("docker") and not os.path.exists(root):
        c["note"] = "Docker is not installed."
        return c
    if run(["docker", "info", "--format", "{{.ServerVersion}}"], timeout=10).returncode != 0:
        c["warning"] = "Docker Desktop is not running. Start it to see details and clean up."
        return c
    r = run(["docker", "system", "df", "--format", "{{json .}}"], timeout=120)
    rec, vol_total = {}, None
    for line in r.stdout.splitlines():
        try:
            d = json.loads(line)
        except ValueError:
            continue
        t = d.get("Type", "?")
        size = parse_docker_size(d.get("Size"))
        rec[t] = parse_docker_size(d.get("Reclaimable"))
        if t == "Images":
            continue  # listed one by one below
        row = item(None, size, name=t, note="%s reclaimable" % fmt(rec[t]))
        if t == "Local Volumes":
            vol_total = row  # only shown if the per-volume list below can't be had
            continue
        c["items"].append(row)
    # Docker's own "reclaimable" figure for images is wrong with the containerd image store
    # (it counts images that running containers use). Work out which images are really unused.
    users = {}  # image ref / id -> [container names]
    vol_users = {}  # volume name -> [container names]
    ids = run(["docker", "ps", "-aq"], timeout=30).stdout.split()
    if ids:
        ins = run(["docker", "inspect", "--format", "{{.Image}}|{{.Config.Image}}|{{.Name}}|{{.State.Status}}"
                   '|{{range .Mounts}}{{if eq .Type "volume"}}{{.Name}},{{end}}{{end}}'] + ids, timeout=60)
        for line in ins.stdout.splitlines():
            parts = line.split("|")
            if len(parts) != 5:
                continue
            sha, ref, cname, status, vols = parts
            label = "%s (%s)" % (cname.lstrip("/"), status)
            for v in filter(None, vols.split(",")):
                vol_users.setdefault(v, []).append(label)
            for k in (sha.replace("sha256:", "")[:12], ref, ref + ":latest" if ":" not in ref else ref):
                users.setdefault(k, []).append(label)
    unused_total = 0
    for line in run(["docker", "image", "ls", "--format", "{{json .}}"], timeout=60).stdout.splitlines():
        try:
            im = json.loads(line)
        except ValueError:
            continue
        repo, tag, iid = im.get("Repository"), im.get("Tag"), (im.get("ID") or "")[:12]
        ref = "%s:%s" % (repo, tag) if repo and repo != "<none>" else iid
        size = parse_docker_size(im.get("Size"))
        used = sorted(set(users.get(ref, []) + users.get(iid, [])))
        if used:
            note = "In use by " + ", ".join(used[:3]) + (" +%d more" % (len(used) - 3) if len(used) > 3 else "")
        else:
            note = "Not used by any container"
            unused_total += size
        c["items"].append(item(None, size, name="Image · " + ref, note=note,
                               risk=None if used else "regenerates"))
    rec["Images"] = unused_total
    # every volume with its size, and who mounts it
    try:
        vols = json.loads(run(["docker", "system", "df", "-v", "--format", "{{json .}}"], timeout=180).stdout).get("Volumes") or []
    except ValueError:
        vols = []
    for v in vols:
        name, size = v.get("Name") or "?", parse_docker_size(v.get("Size"))
        if size < 1000 ** 2:
            continue  # empty and near-empty volumes would only pad the list
        used = sorted(set(vol_users.get(name, [])))
        shown = "anonymous %s" % name[:12] if re.fullmatch(r"[0-9a-f]{64}", name) else name
        c["items"].append(item(None, size, name="Volume · " + shown, risk=None if used else "careful",
                               note="In use by " + ", ".join(used[:3]) + (" +%d more" % (len(used) - 3) if len(used) > 3 else "")
                               if used else "Not used by any container. 'Remove unused volumes' would delete it."))
    if vol_total and not vols:
        c["items"].append(vol_total)
    c["items"].sort(key=lambda i: -(i["size"] or 0))
    c["actions"] = [
        {"id": "docker_build", "label": "Clear build cache", "risk": "safe",
         "est": rec.get("Build Cache", 0),
         "desc": "Runs `docker builder prune -af`. Layers are rebuilt the next time you build."},
        {"id": "docker_images", "label": "Remove unused images", "risk": "regenerates",
         "est": rec.get("Images", 0),
         "desc": "Runs `docker image prune -af`. Deletes images that no container uses (running or stopped). Downloaded images get pulled again when you need them; images you built yourself have to be rebuilt. Images your containers use are never touched. To free those, remove the project's containers first (`docker compose down`)."},
        {"id": "docker_containers", "label": "Remove stopped containers", "risk": "careful",
         "est": rec.get("Containers", 0),
         "desc": "Runs `docker container prune -f`. Stopped containers and their writable layers are deleted."},
        {"id": "docker_volumes", "label": "Remove unused volumes", "risk": "careful",
         "est": rec.get("Local Volumes", 0),
         "desc": "Runs `docker volume prune -af`. Deletes volumes that no container uses. Database data in them is lost forever."},
    ]
    c["note"] = ("Docker keeps everything inside one disk image, which gives space back to macOS gradually after a prune "
                 "(often within a minute). Images and volumes used by your containers can't be pruned; the list below shows which container uses each one.")
    return c


# Folders every Electron app keeps in its data folder: action, risk, note
ELECTRON_CACHES = {
    "Cache": ("clear", "safe", "App cache."),
    "Code Cache": ("clear", "safe", "App cache."),
    "GPUCache": ("clear", "safe", "App cache."),
    "DawnGraphiteCache": ("clear", "safe", "App cache."),
    "DawnWebGPUCache": ("clear", "safe", "App cache."),
    "blob_storage": ("clear", "regenerates", "Temporary attachments."),
    "Crashpad": ("clear", "safe", "Crash reports."),
    "logs": ("clear", "safe", "Log files."),
}
OPENAI_SUPPORT = ("Codex", "com.openai.chat", "com.openai.codex", "OpenAI")  # in ~/Library/Application Support


def scan_openai():
    c = category("openai", "OpenAI", "ChatGPT and Codex data")
    for n in OPENAI_SUPPORT:
        root = H("Library/Application Support", n)
        if not os.path.isdir(root):
            continue
        c["roots"].append(root)
        total, kids = du_children(root)
        c["size"] += total
        for p, b in kids:
            # only the Codex desktop app's standard caches are cleanable; everything else is look-only
            a, r, note = ELECTRON_CACHES.get(os.path.basename(p), ("none", None, None)) if n == "Codex" else ("none", None, None)
            if b >= 1000 ** 2:
                c["items"].append(item(p, b, a, r, note, quit="Codex" if a != "none" else None,
                                       name="%s › %s" % (n, os.path.basename(p))))
    dot = H(".codex")
    if os.path.isdir(dot):
        c["roots"].append(dot)
        total, kids = du_children(dot)
        c["size"] += total
        for p, b in kids:
            if b >= 1000 ** 2:
                c["items"].append(item(p, b, name=".codex › %s" % os.path.basename(p),
                                       note="Codex sessions, plug-ins and settings. Manage it from Codex."))
    c["items"].sort(key=lambda i: -(i["size"] or 0))
    c["note"] = ("Codex's downloaded runtimes are on the Developer caches card, and the ChatGPT app itself is on "
                 "the Apps card.")
    return c


def scan_claude():
    c = category("claude", "Claude", "Claude desktop app data")
    root = H("Library/Application Support/Claude")
    c["roots"] = [root] if os.path.exists(root) else []
    total, kids = du_children(root)
    c["size"] = total
    policy = dict(ELECTRON_CACHES, vm_bundles=(
        "clear", "regenerates",
        "Sandbox VM used by Claude's agent features. Re-downloads (several GB) the next time you use them."))
    for p, b in kids:
        a, r, n = policy.get(os.path.basename(p), ("none", None, None))
        c["items"].append(item(p, b, a, r, n, quit="Claude" if a != "none" else None))
    for extra in (H(".claude"),):
        if os.path.isdir(extra):
            b = du_total(extra) or 0
            c["size"] += b
            c["items"].append(item(extra, b, note="Claude Code settings & history"))
    return c


def scan_browsers():
    c = category("browsers", "Browsers", "Browser caches and site data")
    for label, proc, sup, cac in BROWSERS:
        sup_p = H("Library/Application Support", sup)
        cac_p = H("Library/Caches", cac)
        if not os.path.isdir(sup_p) and not os.path.isdir(cac_p):
            continue
        c["roots"].append(sup_p if os.path.isdir(sup_p) else cac_p)
        cache_b = du_total(cac_p) or 0
        btotal = (du_total(sup_p) or 0) + cache_b
        c["size"] += btotal
        listed = 0
        if os.path.isdir(cac_p):
            b = cache_b
            listed += b
            c["items"].append(item(cac_p, b, "clear", "safe", "Disk cache. Rebuilt as you browse.",
                                   quit=proc, name="%s · disk cache" % label))
        profiles = []
        if os.path.isdir(sup_p):
            for n in sorted(os.listdir(sup_p)):
                if n == "Default" or n.startswith("Profile "):
                    profiles.append(n)
        for prof in profiles:
            for sub, plabel, risk, note in BROWSER_PARTS:
                p = os.path.join(sup_p, prof, sub)
                if os.path.isdir(p):
                    b = du_total(p) or 0
                    if b < 5 * 1000 ** 2:
                        continue
                    listed += b
                    c["items"].append(item(p, b, "clear", risk, note, quit=proc,
                                           name="%s · %s · %s" % (label, prof, plabel)))
        rest = btotal - listed
        if rest > 0:
            c["items"].append(item(sup_p, rest, "none", None,
                                   "History, bookmarks, extensions, passwords. Not touched.",
                                   name="%s · everything else" % label))
    c["items"].sort(key=lambda i: -(i["size"] or 0))
    c["note"] = "The browser has to be closed to clean it. You'll get a button to quit it."
    return c


def scan_caches():
    c = category("caches", "App caches", "~/Library/Caches. Apps rebuild these.")
    root = H("Library/Caches")
    c["roots"] = [root]
    total, kids = du_children(root)
    est = 0
    for p, b in kids:
        n = os.path.basename(p)
        if n in CACHE_EXCLUDE:
            total -= b
            continue
        if n == "Google":  # Chrome's cache is on the Browsers card
            cb = du_total(os.path.join(p, "Chrome")) or 0
            total -= cb
            b -= cb
        if n.startswith("com.apple.") or n in ("CloudKit", "FamilyCircle", "GeoServices"):
            c["items"].append(item(p, b, "none", None, "macOS system cache. Left alone."))
        else:
            c["items"].append(item(p, b, "clear", "safe", None))
            est += b
    c["size"] = max(total, 0)
    annotate_owners(c["items"], set())
    for i in c["items"]:  # caches stay "clear" (they're caches either way)
        if i.get("owner", {}).get("status") == "orphan" and i["action"] == "trash":
            i["action"], i["risk"] = "clear", "safe"
    c["actions"] = [{"id": "caches_all", "label": "Clear all app caches", "risk": "safe", "est": est,
                     "desc": "Empties every non-Apple folder in ~/Library/Caches. Apps rebuild them. Some may start slower the first time."}]
    return c


def scan_dev():
    c = category("dev", "Developer caches", "Package managers, models, toolchains")
    seen = set()
    for label, p, risk, note in DEV_TOOLS:
        if os.path.isdir(p):
            seen.add(os.path.realpath(p))
            b = du_total(p) or 0
            c["size"] += b
            c["items"].append(item(p, b, "clear", risk, note, name=label))
    for parent in (H(".cache"), H(".npm")):
        if not os.path.isdir(parent):
            continue
        _, kids = du_children(parent)
        for p, b in kids:
            rp = os.path.realpath(p)
            if rp in seen or any(rp.startswith(s + "/") for s in seen):
                continue  # already listed as a named tool
            inner = [s for s in seen if s.startswith(rp + "/")]
            if inner:
                # contains a named tool (e.g. ~/.npm holds _cacache): count only the remainder
                b -= sum(i["size"] for i in c["items"]
                         if i["path"] and os.path.realpath(i["path"]) in inner)
            if b < 50 * 1000 ** 2:
                continue
            c["size"] += b
            c["items"].append(item(p, b, "clear", "regenerates", "Tool cache in %s" % parent.replace(HOME, "~")))
    c["roots"] = [x for x in (H(".cache"), H(".npm"), H("Library/Caches")) if os.path.isdir(x)]
    c["items"].sort(key=lambda i: -(i["size"] or 0))
    safe = sum(i["size"] for i in c["items"] if i["risk"] == "safe")
    c["actions"] = [{"id": "dev_safe", "label": "Clear safe dev caches", "risk": "safe", "est": safe,
                     "desc": "Clears the items marked SAFE (npm, pip, Homebrew, uv, build products…). Packages are re-downloaded when needed."}]
    return c


def scan_folder(cid, name, blurb, path, action="trash", risk="careful"):
    c = category(cid, name, blurb)
    c["roots"] = [path]
    total, kids = du_children(path)
    c["size"] = total
    for p, b in kids:
        c["items"].append(item(p, b, action, risk, None))
    # loose files at top level (du -d1 lists only dirs on macOS? it lists dirs; files aggregated into root)
    try:
        for n in os.listdir(path):
            p = os.path.join(path, n)
            if os.path.isfile(p) and not os.path.islink(p) and not n.startswith("."):
                st = os.lstat(p)
                b = st.st_blocks * 512
                if b > 1000 ** 2 and not any(i["path"] == p for i in c["items"]):
                    c["items"].append(item(p, b, action, risk, None))
    except OSError:
        pass
    c["items"].sort(key=lambda i: -(i["size"] or 0))
    return c


def scan_downloads():
    c = scan_folder("downloads", "Downloads", "Everything you ever downloaded", H("Downloads"))
    inst = [i for i in c["items"] if i["path"] and i["path"].lower().endswith((".dmg", ".pkg"))]
    for i in inst:
        i["note"] = "Installer. Usually safe to remove once the app is installed."
        i["risk"] = "regenerates"
    old = time.time() - 60 * 86400
    for i in c["items"]:
        if i.get("mtime") and i["mtime"] < old and not i["note"]:
            i["note"] = "Untouched for 60+ days"
    if inst:
        c["actions"] = [{"id": "downloads_installers", "label": "Trash old installers (.dmg/.pkg)",
                         "risk": "regenerates", "est": sum(i["size"] for i in inst),
                         "desc": "Moves %d installer files from Downloads to the Trash. Empty the Trash to actually free the space." % len(inst)}]
    return c


def scan_documents():
    return scan_folder("documents", "Documents", "Your documents. Review by hand.", H("Documents"))


def scan_media():
    c = category("media", "Media", "Movies, Music, Pictures")
    for sub in ("Movies", "Music", "Pictures"):
        p = H(sub)
        if not os.path.isdir(p):
            continue
        c["roots"].append(p)
        total, kids = du_children(p)
        c["size"] += total
        for kp, b in kids:
            lib = kp.endswith((".photoslibrary", ".musiclibrary", ".tvlibrary")) or os.path.basename(kp) in ("Music", "TV")
            c["items"].append(item(kp, b, "none" if lib else "trash", None if lib else "careful",
                                   "Library: manage it from its app." if lib else None,
                                   name="%s / %s" % (sub, os.path.basename(kp))))
    c["items"].sort(key=lambda i: -(i["size"] or 0))
    return c


# --------------------------------------------------------------------------- app ownership
# Figures out which installed app (if any) a data folder belongs to, so folders
# left behind by uninstalled apps can be spotted.

_IDX = {"t": 0, "data": None}
_IDX_LOCK = threading.Lock()
_LAST_USED = {}
RDNS = re.compile(r"^[A-Za-z0-9-]+(\.[A-Za-z0-9_-]+){2,}$")
GENERIC_TOKENS = {"com", "net", "org", "co", "io", "app", "apps", "inc", "www", "github", "group", "mac",
                  "macos", "osx", "desktop", "helper", "shared", "plugin", "plugins"}
# Big folders that belong to macOS itself, not to an app you can uninstall.
SYSTEM_NAMES = {"mobilesync", "knowledge", "clouddocs", "fileprovider", "callhistorydb", "addressbook",
                "icloud", "photos", "animoji", "crashreporter", "syncservices", "dock", "icdd",
                "accessibilitybundles", "mobiledocuments", "mail", "messages", "safari", "metadata",
                "preferences", "logs", "fonts", "keychains", "calendars", "cookies", "webkit",
                "httpstorages", "savedapplicationstate", "autosaveinformation", "languagemodeling",
                "suggestions", "trial", "biome", "duetexpertcenter", "intelligenceplatform",
                "daemoncontainers", "assistant", "spelling", "sharing", "personalizationportrait",
                "frameworks", "updates", "extensions", "printers", "imagecapture", "cloudstorage",
                "staging", "applesupport", "apple", "audio", "developer", "accounts", "homekit",
                "news", "stocks", "weather", "reminders", "shortcuts", "translation", "finance",
                "containermanager", "coreparsec", "geoservices", "familycircle", "cloudkit",
                "videoconference", "storagemanagement", "contextstoreagent", "dictionaries",
                "screensavers", "sounds", "inputmethods", "keyboardlayouts", "colorpickers",
                "services", "compositions", "filesystems", "bundles", "nonsharedcache", "commandlinetools",
                "xcode", "coresimulator", "familycircled", "passkit", "askpermissiond", "gamekit",
                "mbuseragent", "remoteconfiguration", "jetpackcache", "cleanupatstartup"}
# Libraries several apps share. Folder name -> [(app label, bundle id)]
APPLE_MUSIC_APPS = [("Logic Pro", "com.apple.logic10"), ("GarageBand", "com.apple.garageband10"),
                    ("MainStage", "com.apple.mainstage3")]
SHARED_LIBS = {"Logic": APPLE_MUSIC_APPS, "GarageBand": APPLE_MUSIC_APPS, "Apple Loops": APPLE_MUSIC_APPS}
SHARED_NOTES = {"Logic": "Logic Pro's sound library. GarageBand and MainStage use it too, so removing it can break "
                         "their instruments. GarageBand can re-download its own essentials "
                         "(GarageBand › Sound Library › Reinstall Essential Sound Library)."}


def norm(s):
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def name_match(folder, app):
    """Folder name 'Logic' matches app 'Logic Pro', 'Quake3' matches 'ioquake3' - never the other way round
    (so a folder 'Codex' doesn't match an app called 'Code')."""
    if not folder or not app:
        return False
    if folder == app:
        return True
    return (len(folder) >= 4 and app.startswith(folder)) or (len(folder) >= 5 and folder in app)


def vendor_tokens(bid):
    parts = (bid or "").lower().split(".")
    return {norm(p) for p in parts[:-1] if len(norm(p)) >= 3 and norm(p) not in GENERIC_TOKENS}


def last_used(path):
    if path in _LAST_USED:
        return _LAST_USED[path]
    t = None
    r = run(["mdls", "-name", "kMDItemLastUsedDate", "-raw", path], timeout=10)
    m = re.match(r"(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d) ([+-]\d{4})", r.stdout or "")
    if m:
        try:
            t = calendar.timegm(time.strptime(m.group(1), "%Y-%m-%d %H:%M:%S"))
        except ValueError:
            t = None
    _LAST_USED[path] = t
    return t


def app_index():
    with _IDX_LOCK:
        if _IDX["data"] and time.time() - _IDX["t"] < 300:
            return _IDX["data"]
        paths, extra = set(), []
        for root in ("/Applications", H("Applications"), "/System/Applications",
                     "/System/Applications/Utilities", "/Applications/Utilities"):
            if not os.path.isdir(root):
                continue
            for n in os.listdir(root):
                p = os.path.join(root, n)
                if n.endswith(".app"):
                    paths.add(p)
                elif os.path.isdir(p) and not n.startswith("."):
                    extra.append(p)  # e.g. /Applications/Native Instruments, /Applications/qbj3
                    try:
                        paths.update(os.path.join(p, m) for m in os.listdir(p) if m.endswith(".app"))
                    except OSError:
                        pass
        md = run(["mdfind", "kMDItemContentType == com.apple.application-bundle"], timeout=60)
        for p in md.stdout.splitlines():
            # apps stored inside a Library folder are usually a vendor's helper, which would
            # make the vendor's own data folder look "in use" - skip them
            if p.endswith(".app") and ".app/" not in p and "/Library/" not in p and "/.Trash/" not in p:
                paths.add(p)
        apps = []
        for p in paths:
            try:
                with open(os.path.join(p, "Contents", "Info.plist"), "rb") as f:
                    info = plistlib.load(f)
            except Exception:
                info = {}
            label = os.path.basename(p)[:-4]
            bid = str(info.get("CFBundleIdentifier") or "").lower()
            names = {norm(label), norm(str(info.get("CFBundleName") or "")),
                     norm(str(info.get("CFBundleExecutable") or "")), norm(str(info.get("CFBundleDisplayName") or ""))}
            names.discard("")
            apps.append({"path": p, "label": label, "bid": bid, "names": names, "vendors": vendor_tokens(bid)})
        for p in extra:
            apps.append({"path": p, "label": os.path.basename(p), "bid": "", "names": {norm(os.path.basename(p))},
                         "vendors": set()})
        plugins = []
        for root in ("/Library/Audio/Plug-Ins", H("Library/Audio/Plug-Ins")):
            if not os.path.isdir(root):
                continue
            for sub in os.listdir(root):
                sp = os.path.join(root, sub)
                if not os.path.isdir(sp):
                    continue
                for n in os.listdir(sp):
                    base = os.path.splitext(n)[0]
                    plugins.append({"label": "%s plug-in" % base, "names": {norm(base)}})
        tools = set()
        if shutil.which("brew"):
            for args in (["--cask"], ["--formula"]):
                tools |= {norm(x) for x in run(["brew", "list", "-1"] + args, timeout=60).stdout.split()}
        data = {"apps": apps, "plugins": plugins, "tools": tools,
                "bids": {a["bid"]: a for a in apps if a["bid"]}}
        _IDX.update(t=time.time(), data=data)
        return data


def _installed(a, extra_note=None):
    o = {"status": "installed", "label": a["label"], "app_path": a["path"], "last_used": None}
    if a["path"].endswith(".app"):
        o["last_used"] = last_used(a["path"])
    if extra_note:
        o["note"] = extra_note
    return o


def owner_of(name, idx=None):
    """Return {"status": installed|maybe|orphan|system, "label", "note", ...} for a data folder name."""
    idx = idx or app_index()
    if name in SHARED_LIBS:
        fam = SHARED_LIBS[name]
        have = [lbl for lbl, bid in fam if bid in idx["bids"]]
        missing = [lbl for lbl, bid in fam if bid not in idx["bids"]]
        if not have:
            return {"status": "orphan", "label": "No app found",
                    "note": "None of %s is installed. Likely left over." % ", ".join(l for l, _ in fam)}
        o = _installed(idx["bids"][dict(fam)[have[0]]])
        o["label"] = " & ".join(have)
        o["note"] = "Used by %s." % " and ".join(have) + (" %s not installed." % ", ".join(missing) if missing else "")
        o["shared"] = True
        return o
    if RDNS.match(name):
        sid = re.sub(r"^[A-Z0-9]{10}\.", "", name)
        sid = re.sub(r"^group\.", "", sid).lower()
        for a in idx["apps"]:
            b = a["bid"]
            if b and (sid == b or sid.startswith(b + ".") or b.startswith(sid + ".")):
                return _installed(a)
        if sid.startswith("com.apple."):
            return {"status": "system", "label": "macOS"}
        toks = vendor_tokens(sid + ".x")
        for a in idx["apps"]:
            if toks & a["vendors"]:
                return {"status": "maybe", "label": "Possibly unused",
                        "note": "No app with this ID, but %s from the same developer is installed." % a["label"]}
        return {"status": "orphan", "label": "No app found",
                "note": "No installed app uses the ID %s. Likely left over from an uninstalled app." % sid}
    fn = norm(name)
    if not fn:
        return None
    if fn in SYSTEM_NAMES:
        return {"status": "system", "label": "macOS"}
    for a in idx["apps"]:
        if any(name_match(fn, x) for x in a["names"]):
            return _installed(a)
    for p in idx["plugins"]:
        if any(name_match(fn, x) for x in p["names"]):
            return {"status": "installed", "label": p["label"]}
    low = name.lower()
    if fn in idx["tools"] or any(shutil.which(x) for x in (name, low, low + "3")):
        return {"status": "installed", "label": "command-line tool"}
    for a in idx["apps"]:
        if any(name_match(fn, v) for v in a["vendors"]):
            o = _installed(a)
            o["label"] = "%s (same developer)" % a["label"]
            o["vendor"] = True
            return o
    if name == low and " " not in name:
        return {"status": "maybe", "label": "Possibly unused",
                "note": "Looks like data from a command-line tool or script (e.g. a Python package). "
                        "Those can't be traced to an app, so check what it is first."}
    return {"status": "orphan", "label": "No app found",
            "note": "No installed app, plug-in or tool matches \"%s\". Likely left over from an uninstalled app." % name}


def child_owner(name, idx):
    """Stricter check for sub-folders of a developer folder (e.g. IK Multimedia/T-RackS 5)."""
    fn = norm(name)
    for a in idx["apps"]:
        if any(name_match(fn, x) for x in a["names"]):
            return _installed(a)
    for p in idx["plugins"]:
        if any(name_match(fn, x) for x in p["names"]):
            return {"status": "installed", "label": p["label"]}
    return {"status": "maybe", "label": "Possibly unused",
            "note": "No app or plug-in called \"%s\" is installed, though other software from this developer is." % name}


def annotate_owners(items, roots_for_children):
    """Attach item["owner"] to data folders; mark home-folder leftovers as trashable."""
    idx = app_index()
    extra = []
    for i in items:
        p = i.get("path")
        if not p:
            continue
        parent, n = os.path.dirname(p), os.path.basename(p)
        if parent in ("/Applications", H("Applications")):
            i["owner"] = {"status": "app", "label": "App", "last_used": last_used(p) if p.endswith(".app") else None}
            continue
        if parent == "/Library/Audio" and n not in SHARED_LIBS:
            continue
        if parent == "/opt" or p.startswith("/opt/"):
            continue
        o = owner_of(n, idx)
        if not o:
            continue
        if n in SHARED_NOTES:
            o["note"] = (o.get("note", "") + " " + SHARED_NOTES[n]).strip()
        recent = i.get("mtime") and time.time() - i["mtime"] < 14 * 86400
        if o["status"] == "orphan" and recent:
            o = {"status": "maybe", "label": "Possibly unused",
                 "note": "No installed app matches \"%s\", but the folder changed in the last two weeks, "
                         "so something on this Mac (maybe a command-line tool) still uses it." % n}
        if o["status"] == "orphan" and parent in (H("Library"), H("Library/Group Containers")):
            # name matching is weakest here (macOS's own folders, team-ID containers shared by a
            # suite such as Office): never offer to trash these on a guess
            o = {"status": "maybe", "label": "Possibly unused",
                 "note": "No installed app matches \"%s\", but folders in this place often belong to macOS "
                         "or to a group of apps, so Space Out won't remove it. Check it in Finder." % n}
        if n in SHARED_LIBS or o["status"] in ("orphan", "maybe"):
            i["note"] = None  # the ownership note says it better
        i["owner"] = o
        if o["status"] == "orphan" and p.startswith(HOME + "/"):
            i["action"], i["risk"] = "trash", "careful"
        # look one level deeper into developer folders (one folder per product)
        if o.get("vendor") and parent in roots_for_children and (i["size"] or 0) >= 1000 ** 3:
            _, kids = du_children(p)
            for kp, kb in kids:
                if kb < 300 * 1000 ** 2:
                    continue
                ko = child_owner(os.path.basename(kp), idx)
                ch = item(kp, kb, "trash" if (ko["status"] != "installed" and kp.startswith(HOME + "/")) else "none",
                          "careful" if ko["status"] != "installed" else None, None,
                          name="%s › %s" % (i["name"].split(" (")[0], os.path.basename(kp)))
                ch["owner"], ch["child"] = ko, True
                extra.append(ch)
    items.extend(extra)


def scan_apps():
    c = category("apps", "Apps & app data", "Installed apps, their data, sound libraries")
    groups = [
        ("/Applications", None, "App"),
        (H("Applications"), None, "App"),
        (H("Library/Application Support"), {"Claude", "BraveSoftware", "Microsoft Edge", "Arc"} | set(OPENAI_SUPPORT), "Data"),
        (H("Library/Group Containers"), None, "Data"),
        (H("Library/Containers"), {"com.docker.docker"}, "Data"),
        (H("Library"), {"Application Support", "Caches", "Containers", "Group Containers", "Developer", "pnpm"}, "Data"),
        ("/Library/Application Support", None, "Shared"),
        ("/Library/Audio", None, "Shared"),
        ("/Library/Developer", None, "Shared"),
        ("/opt/homebrew", None, "Shared"),
    ]
    sound = ("Logic", "GarageBand", "KORG", "IK Multimedia", "Native Instruments", "Arturia",
             "Apple Loops", "Spectrasonics", "Steinberg", "Ableton")
    for root, excl, kind in groups:
        if not os.path.isdir(root):
            continue
        c["roots"].append(root)
        if root == H("Library"):  # only the folders no other card measures
            kids = []
            for n in os.listdir(root):
                p = os.path.join(root, n)
                if n not in excl and os.path.isdir(p) and not os.path.islink(p):
                    kids.append((p, du_total(p) or 0))
            total = sum(b for _, b in kids)
        else:
            total, kids = du_children(root)
        for p, b in kids:
            n = os.path.basename(p)
            if excl and n in excl:
                total -= b
                continue
            if n == "Google" and kind == "Data" and os.path.isdir(os.path.join(p, "Chrome")):
                cb = du_total(os.path.join(p, "Chrome")) or 0
                total -= cb
                b -= cb
            if b < 100 * 1000 ** 2 and not (kind == "App" and n.endswith(".app")):
                continue
            if kind == "App":
                note, label = "Installed app. Drag it to the Trash to uninstall.", n
            elif kind == "Shared":
                label = "%s (%s)" % (n, root)
                if any(x.lower() in n.lower() for x in sound) or root == "/Library/Audio":
                    note = ("Sound library / instruments shared by all users. Remove unused packs from the app itself "
                            "(e.g. Logic Pro › Sound Library › Open Sound Library Manager) or move them to an external drive.")
                elif root == "/opt/homebrew":
                    note = "Homebrew packages. Run `brew autoremove` and `brew cleanup --prune=all`, or uninstall formulas you don't use."
                else:
                    note = "Shared app data (admin). Remove it from the app or uninstall the app."
            elif n in ("Thunderbird", "Mail"):
                note, label = ("Your email, stored on this Mac. Delete old mail and big attachments in the app, "
                               "then compact folders (Thunderbird: File › Compact Folders)."), "%s (email)" % n
            else:
                note, label = "Clean it from inside the app, or uninstall the app.", "%s (data)" % n
            c["items"].append(item(p, b, "none", None, note, name=label))
        c["size"] += max(total, 0)
    annotate_owners(c["items"], {H("Library/Application Support"), "/Library/Application Support"})
    c["items"].sort(key=lambda i: -(i["size"] or 0))
    c["note"] = "Mostly look-only. To reclaim, uninstall unused apps or clear their data from inside the app (e.g. Telegram › Settings › Data and Storage). Folders marked 'No app found' are probably left over from apps you uninstalled."
    return c


HOME_COVERED = {"Library", "Documents", "Downloads", "Movies", "Music", "Pictures", ".Trash",
                ".cache", ".npm", ".claude", ".codex", "Applications"}


def scan_home_other():
    c = category("home", "Rest of home folder", "Desktop, projects, hidden folders")
    c["roots"] = [HOME]
    for n in os.listdir(HOME):
        if n in HOME_COVERED:
            continue
        p = H(n)
        if os.path.islink(p):
            continue
        if os.path.isdir(p):
            b = du_total(p) or 0
            # dev caches inside it (e.g. ~/.gradle/caches) are on the Developer card
            b = max(b - sum(du_total(t[1]) or 0 for t in DEV_TOOLS if t[1].startswith(p + "/")), 0)
        else:
            try:
                b = os.lstat(p).st_blocks * 512
            except OSError:
                continue
        c["size"] += b
        if b >= 20 * 1000 ** 2:
            hidden = n.startswith(".")
            c["items"].append(item(p, b, "none" if p in FORBIDDEN else "trash", "careful",
                                   "Hidden tool folder. Check what it is first." if hidden else None))
    c["items"].sort(key=lambda i: -(i["size"] or 0))
    return c


TRASH_SCRIPT = [  # one "name<TAB>size in KB" line per item; whole KB avoids locale-formatted reals
    'tell application "Finder"', 'set ns to name of every item of trash',
    'set ss to physical size of every item of trash', 'end tell', 'set out to ""',
    'repeat with k from 1 to count of ns', 'set s to 0', 'try', 'set s to ((item k of ss) div 1024) as integer',
    'end try', 'set out to out & (item k of ns) & tab & s & linefeed', 'end repeat', 'return out']


def scan_trash():
    c = category("trash", "Trash", "Deleted, but still using space")
    p = H(".Trash")
    c["roots"] = [p]
    # Ask Finder: it sees the Trash (all volumes, loose files too) even without Full Disk Access
    r = run(["osascript"] + [a for line in TRASH_SCRIPT for a in ("-e", line)], timeout=120)
    size = None
    if r.returncode == 0:
        for line in r.stdout.splitlines():
            name, _, kb = line.rpartition("\t")
            if name and kb.strip().isdigit():
                c["items"].append(item(None, int(kb) * 1024, name=name))
        c["items"].sort(key=lambda i: -i["size"])
        size = sum(i["size"] for i in c["items"])
    else:
        size = du_total(p)
    if size is None:
        c["size"] = None
        c["note"] = "macOS doesn't let Terminal read the Trash size (it needs Full Disk Access). Emptying still works."
        est = None
    else:
        c["size"] = size
        est = size
    c["actions"] = [{"id": "trash_empty", "label": "Empty Trash", "risk": "careful", "est": est,
                     "desc": "Permanently deletes everything in the Trash, through Finder. This can't be undone."}]
    return c


def scan_system():
    c = category("system", "System & other", "macOS itself, swap, and data macOS won't let us measure")
    # macOS's own APFS volumes (System, Preboot, Recovery, VM/swap)
    r = run(["diskutil", "apfs", "list", "-plist"], timeout=30)
    try:
        conts = plistlib.loads(r.stdout.encode()).get("Containers", [])
    except Exception:
        conts = []
    labels = {"System": ("macOS", "The operating system itself (read-only, sealed)."),
              "Preboot": ("macOS boot files", "Needed to start up. Grows a bit with each macOS update."),
              "Recovery": ("Recovery system", "Used to repair/reinstall macOS."),
              "VM": ("Swap & sleep image", "Virtual memory. Shrinks after a restart, grows when RAM is tight.")}
    for cont in conts:
        vols = cont.get("Volumes", [])
        if not any("Data" in v.get("Roles", []) for v in vols) or not any("System" in v.get("Roles", []) for v in vols):
            continue
        for v in vols:
            role = next((x for x in v.get("Roles", []) if x in labels), None)
            if role:
                name, note = labels[role]
                c["items"].append(item(None, v.get("CapacityInUse", 0), name=name, note=note))
        break
    # Data-volume folders outside your home that other cards don't cover
    var = du_total("/private/var", ignore="X") or 0  # X = code-signing clones, which take no real space
    ut = user_temp_dir()
    if ut and ut.startswith("/private/var/"):
        var = max(var - (du_total(ut) or 0), 0)  # it has its own card, Temporary files
    c["items"].append(item("/private/var", var, name="System files (/private/var)",
                           note="Logs, temp files, system databases. Only the readable part is counted."))
    lib_total, lib_kids = du_children("/Library")
    other_lib = lib_total - sum(b for p, b in lib_kids if os.path.basename(p) in ("Application Support", "Audio", "Developer"))
    c["items"].append(item("/Library", other_lib, name="Other shared files (/Library)",
                           note="Fonts, frameworks, updates, drivers shared by all users."))
    shared = du_total("/Users/Shared") or 0
    if shared > 50 * 1000 ** 2:
        c["items"].append(item("/Users/Shared", shared, name="Shared user folder (/Users/Shared)"))
    c["items"].sort(key=lambda i: -(i["size"] or 0))
    r = run(["tmutil", "listlocalsnapshots", "/"], timeout=20)
    snaps = [l for l in r.stdout.splitlines() if "com.apple" in l]
    c["items"].append(item(None, None, name="Time Machine local snapshots",
                           note="%d snapshot(s)" % len(snaps)))
    c["actions"] = [{"id": "open_fda", "label": "Open Full Disk Access settings", "risk": None, "est": None,
                     "desc": "Opens System Settings › Privacy & Security › Full Disk Access. Turn on your terminal app "
                             "(or Space Out), then quit and reopen Space Out. The 'Not measurable' line then gets split "
                             "into the real folders (Mail, Messages, Photos, app containers…)."}]
    if snaps:
        c["actions"] += [{"id": "snapshots_thin", "label": "Thin local snapshots", "risk": "safe", "est": None,
                         "desc": "Asks Time Machine to release space held by local snapshots (`tmutil thinlocalsnapshots`). Your Time Machine backup disk isn't touched."}]
    c["note"] = ("macOS itself is the first few lines and can't be shrunk. The 'Not measurable' line is real data that macOS "
                 "won't let this app look at (Mail, Messages, Photos, Safari, iCloud, some app containers, the Spotlight "
                 "index). It isn't lost space, just hidden. Give Full Disk Access with the button below and it moves "
                 "into the right cards.")
    return c


def scan_large():
    c = category("large", "Big files (>1 GB)", "Single huge files anywhere in your home")
    c["overlay"] = True
    r = run(["mdfind", "-onlyin", HOME, "kMDItemFSSize > 1000000000"], timeout=120)
    managed = (H("Library/Containers/com.docker.docker"), H("Library/Application Support/Claude/vm_bundles"))
    for p in r.stdout.splitlines():
        p = p.strip()
        if not p or not os.path.exists(p) or os.path.isdir(p):
            continue
        try:
            b = os.lstat(p).st_blocks * 512
        except OSError:
            continue
        if b < 1000 ** 3:
            continue
        if p.startswith(managed) or ".app/" in p or ".photoslibrary/" in p or p.startswith(H("Library") + "/"):
            c["items"].append(item(p, b, "none", None, "Managed by an app. Clean it from the app's own card."))
        else:
            ext = os.path.splitext(p)[1].lower()
            note = "Disk image / VM file" if ext in (".iso", ".img", ".vdi", ".vmdk", ".qcow2", ".utm", ".ova") else None
            c["items"].append(item(p, b, "trash", "careful", note))
    c["items"].sort(key=lambda i: -(i["size"] or 0))
    c["size"] = sum(i["size"] for i in c["items"])
    if not r.stdout.strip():
        c["note"] = "Spotlight found nothing (maybe it's turned off for this disk)."
    else:
        c["note"] = "These files also count in the other cards. This is just a shortcut to the biggest ones."
    return c



# --------------------------------------------------------------------------- temporary files
# /private/tmp is only emptied when the Mac restarts, so tools that leave things there
# (test browsers, build copies, agent scratch folders) can fill the disk for days.

def user_temp_dir():
    """Your own macOS temp folder, /private/var/folders/xx/yyyy/T."""
    r = run(["getconf", "DARWIN_USER_TEMP_DIR"], timeout=5)
    p = (r.stdout or "").strip().rstrip("/")
    return os.path.realpath(p) if p and os.path.isdir(p) else None


def temp_roots():
    return [r for r in ("/private/tmp", user_temp_dir()) if r]


def owned_by_me(p):
    try:
        return os.lstat(p).st_uid == os.getuid()
    except OSError:
        return False


def recently_changed(p, minutes=60):
    """True if anything inside p changed in the last hour (it may still be in use)."""
    r = run(["find", p, "-mmin", "-%d" % minutes, "-print", "-quit"], timeout=60)
    return bool((r.stdout or "").strip()) or "timed out" in (r.stderr or "")  # unknown counts as in use


def in_use_paths():
    """Folders that running programs name on their command line (a test browser's profile, say)."""
    r = run(["ps", "-axww", "-o", "command="], timeout=10)
    return r.stdout or ""


def temp_note(p):
    n = os.path.basename(p)
    if os.path.isdir(os.path.join(p, "Default")) and os.path.exists(os.path.join(p, "Local State")):
        return "A browser profile, probably from a test browser. It keeps the sites' downloaded data."
    if n.startswith("claude-"):
        return "Claude Code's scratch folders. Each session's folder is listed separately below."
    return None


def scan_temp():
    c = category("temp", "Temporary files", "Left in /tmp until the next restart")
    c["roots"] = temp_roots()
    running = in_use_paths()
    for root in c["roots"]:
        total, kids = du_children(root)
        c["size"] += total
        expand = []
        for p, b in kids:
            if b < 50 * 1000 ** 2:
                continue
            mine = owned_by_me(p)
            if mine and os.path.basename(p).startswith("claude-") and b >= GB:
                expand.append(p)
                continue
            c["items"].append(temp_item(p, b, mine, running))
        # Claude Code keeps <project>/<session>/... under claude-<uid>; a whole session is the useful unit
        for top in expand:
            for proj, _ in du_children(top.rstrip("/"))[1]:
                for sess, sb in du_children(proj.rstrip("/"))[1]:
                    if sb >= 50 * 1000 ** 2:
                        proj, sess = proj.rstrip("/"), sess.rstrip("/")
                        c["items"].append(temp_item(sess, sb, True, running,
                                                    name="%s / %s" % (os.path.basename(proj), os.path.basename(sess)),
                                                    note="One Claude Code session's scratch folder: agent notes, test browser "
                                                         "profiles, downloads. Safe to delete once that session has ended."))
    c["items"].sort(key=lambda i: -(i["size"] or 0))
    c["note"] = ("These folders are emptied only when the Mac restarts. Items you own can be deleted here. "
                 "Anything changed in the last hour, or used by a running program, is left alone because it may be in use.")
    return c


def temp_item(p, b, mine, running, name=None, note=None):
    note = note or temp_note(p)
    if not mine:
        return item(p, b, "none", None, "Belongs to another user or to macOS. Left alone.", name=name)
    short = p[len("/private"):] if p.startswith("/private/") else p  # ps may show /var/... or /tmp/...
    if p in running or short in running:
        return item(p, b, "none", None, "A running program is using it right now.", name=name)
    if recently_changed(p):
        return item(p, b, "none", None, (note + " " if note else "") + "Changed in the last hour, so it may be in use.", name=name)
    return item(p, b, "clear", "careful", note, name=name)


SCANNERS = {
    "docker": scan_docker, "claude": scan_claude, "openai": scan_openai, "browsers": scan_browsers,
    "documents": scan_documents, "downloads": scan_downloads, "caches": scan_caches,
    "dev": scan_dev, "apps": scan_apps, "home": scan_home_other, "media": scan_media,
    "temp": scan_temp, "trash": scan_trash, "system": scan_system, "large": scan_large,
}
ORDER = list(SCANNERS)

# --------------------------------------------------------------------------- state

LOCK = threading.Lock()
STATE = {"cats": {}, "scanning": set(), "scan_started": None, "scan_finished": None}


def scan_one(cid):
    with LOCK:
        STATE["scanning"].add(cid)
    try:
        c = SCANNERS[cid]()
    except Exception as e:  # keep the dashboard alive no matter what
        c = category(cid, cid, "")
        c["warning"] = "Scan failed: %s" % e
    c["scanned_at"] = time.time()
    with LOCK:
        STATE["cats"][cid] = c
        STATE["scanning"].discard(cid)


def scan_all():
    with LOCK:
        if STATE["scanning"]:
            return
        STATE["scan_started"] = time.time()
        _IDX["t"] = 0
        STATE["scanning"] = set(ORDER)

    def worker():
        threads = [threading.Thread(target=scan_one, args=(cid,), daemon=True) for cid in ORDER]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        with LOCK:
            STATE["scan_finished"] = time.time()
        save_history()

    threading.Thread(target=worker, daemon=True).start()


def compute_system(cats, d):
    measured = sum((c["size"] or 0) for k, c in cats.items() if k != "system" and not c.get("overlay"))
    return max(d["used"] - measured, 0)


def snapshot():
    with LOCK:
        cats = json.loads(json.dumps(STATE["cats"]))
        scanning = sorted(STATE["scanning"])
        started, finished = STATE["scan_started"], STATE["scan_finished"]
    d = disk()
    if "system" in cats:
        sysc = cats["system"]
        sysc["size"] = compute_system(cats, d)
        known = sum((i["size"] or 0) for i in sysc["items"])
        sysc["items"].append(item(None, max(sysc["size"] - known, 0), name="Not measurable from here",
                                  note="Data macOS hides from this app (Mail, Messages, Photos, Safari, iCloud…). "
                                       "Full Disk Access reveals it."))
        sysc["items"].sort(key=lambda i: -(i["size"] or 0))
    cats["leftovers"] = leftovers(cats)
    return {"disk": d, "cats": cats, "order": ORDER + ["leftovers"], "scanning": scanning,
            "scan_started": started, "scan_finished": finished, "history": load_history(),
            "last_result": STATE.get("last_result")}


def leftovers(cats):
    c = category("leftovers", "Leftovers from removed apps", "Data whose app isn't installed anymore")
    c["overlay"] = True
    for src in ("apps", "caches"):
        for i in (cats.get(src) or {}).get("items", []):
            st = (i.get("owner") or {}).get("status")
            if st in ("orphan", "maybe") and (i["size"] or 0) >= 50 * 1000 ** 2:
                j = dict(i)
                j["source"] = src
                if not j["path"].startswith(HOME + "/"):
                    j["note"] = "Shared folder outside your home. Delete it in Finder (it asks for your password)."
                c["items"].append(j)
    c["items"].sort(key=lambda i: (i["owner"]["status"] != "orphan", -(i["size"] or 0)))
    # don't count a sub-folder twice when its parent is listed too
    paths = {i["path"] for i in c["items"]}
    c["size"] = sum(i["size"] or 0 for i in c["items"]
                    if i["owner"]["status"] == "orphan" and os.path.dirname(i["path"]) not in paths)
    c["note"] = ("'No app found' means no installed app, plug-in or tool matches the folder, so it's most likely left over. "
                 "'Possibly unused' is a weaker guess. Check those in Finder first. Moving to the Trash is reversible.")
    return c


def load_history():
    try:
        with open(HISTORY_FILE) as f:
            return json.load(f)
    except Exception:
        return []


def save_history():
    s = snapshot()
    h = load_history()
    h.append({"t": time.time(), "free": s["disk"]["free"], "used": s["disk"]["used"],
              "cats": {k: c["size"] for k, c in s["cats"].items()}})
    h = h[-300:]
    os.makedirs(DATA_DIR, exist_ok=True)
    with open(HISTORY_FILE, "w") as f:
        json.dump(h, f)


# --------------------------------------------------------------------------- actions

FORBIDDEN = {HOME, H("Library"), H("Documents"), H("Downloads"), H("Desktop"), H("Movies"),
             H("Music"), H("Pictures"), H("Library/Caches"), H("Library/Application Support"),
             H(".Trash"), "/", "/Applications"}


def check_path(p):
    rp = os.path.realpath(p)
    if p in FORBIDDEN or rp in FORBIDDEN:
        raise ValueError("Refusing to touch %s" % p)
    if rp.startswith(HOME + "/"):
        return p
    roots = temp_roots()
    if rp in roots or os.path.realpath(p.rstrip("/")) in roots:
        raise ValueError("Refusing to touch %s" % p)
    ap = os.path.abspath(p)
    if any(rp.startswith(r + "/") and ap.startswith(r + "/") for r in roots):  # both, so no link leads in
        if not owned_by_me(rp):
            raise ValueError("Not yours: %s" % p)
        return p
    raise ValueError("Outside your home folder: %s" % p)


def clear_contents(p):
    """Delete what's inside p (or p itself if it's a file). Keeps the folder."""
    check_path(p)
    errors = 0
    if os.path.isdir(p) and not os.path.islink(p):
        for n in os.listdir(p):
            cp = os.path.join(p, n)
            try:
                if os.path.isdir(cp) and not os.path.islink(cp):
                    shutil.rmtree(cp)
                else:
                    os.unlink(cp)
            except OSError:
                errors += 1
    elif os.path.lexists(p):
        try:
            os.unlink(p)
        except OSError:
            errors += 1
    return errors


def trash(paths):
    for p in paths:
        check_path(p)
    finder_trash(paths)


def finder_trash(paths):
    """No path checks here: callers validate. Reversible (Finder's Trash)."""
    script = ['on run argv', 'repeat with p in argv',
              'tell application "Finder" to delete (POSIX file (p as text))',
              'end repeat', 'end run']
    cmd = ["osascript"]
    for line in script:
        cmd += ["-e", line]
    r = run(cmd + list(paths), timeout=300)
    if r.returncode != 0:
        raise RuntimeError(r.stderr.strip() or "Finder refused to move the files to the Trash")


# --------------------------------------------------------------------------- uninstall

UNINSTALL_DIRS = ("Application Support", "Caches", "Containers", "Group Containers", "Preferences",
                  "Saved Application State", "HTTPStorages", "WebKit", "Logs", "Application Scripts",
                  "LaunchAgents", "Cookies")  # inside ~/Library
SYSTEM_UNINSTALL_DIRS = ("/Library/Application Support", "/Library/Preferences", "/Library/LaunchAgents",
                         "/Library/LaunchDaemons")  # listed for the user, never removed (they need admin rights)
NAME_DIRS = {"Application Support", "Caches", "Logs"}  # where a folder is named after the app, not its bundle ID


def uninstall_match(entry, folder, bid, names, other_bids):
    """Does `entry` (a file/folder name inside a Library `folder`) belong to the app with bundle ID `bid`?
    Deliberately strict: exact bundle ID (plus suffixes like .plist, .savedState, .helper) or the exact app name."""
    if norm(entry) in SYSTEM_NAMES:
        return False
    sid = re.sub(r"^group\.", "", re.sub(r"^[A-Z0-9]{10}\.", "", entry).lower())
    if sid == bid or sid.startswith(bid + "."):
        # com.foo.app must not swallow the data of a separately installed com.foo.app.other
        return not any(len(o) > len(bid) and (sid == o or sid.startswith(o + ".")) for o in other_bids)
    return folder in NAME_DIRS and entry.lower() in names


def uninstall_plan(app):
    """Everything that goes with an app: [{"path", "size", "trash"}], biggest first.
    trash=False marks system-wide files, which are only shown. Raises ValueError if the app can't be uninstalled."""
    label = os.path.basename(app)[:-4]
    if (os.path.islink(app) or not app.endswith(".app")
            or os.path.dirname(os.path.realpath(app)) not in ("/Applications", H("Applications"))):
        raise ValueError("Only apps in the Applications folder can be uninstalled from here.")
    try:
        with open(os.path.join(app, "Contents", "Info.plist"), "rb") as f:
            info = plistlib.load(f)
    except Exception:
        raise ValueError("Can't read %s's Info.plist, so its files can't be identified." % label)
    bid = str(info.get("CFBundleIdentifier") or "").lower()
    if not bid or bid.startswith("com.apple."):
        raise ValueError("%s is an Apple app. Remove it from Launchpad or the App Store instead." % label)
    exe = str(info.get("CFBundleExecutable") or "")
    if exe and app_running(exe):
        raise ValueError("%s is open. Quit it first, then try again." % label)
    names = {x.lower() for x in (label, str(info.get("CFBundleName") or "")) if len(x) >= 3}
    others = {b for b in app_index()["bids"] if b != bid}
    out = []
    for d, mine in [(H("Library", x), True) for x in UNINSTALL_DIRS] + [(x, False) for x in SYSTEM_UNINSTALL_DIRS]:
        try:
            entries = os.listdir(d)
        except OSError:
            continue
        for n in entries:
            if not uninstall_match(n, os.path.basename(d), bid, names, others):
                continue
            p = os.path.join(d, n)
            if mine:
                try:
                    check_path(p)
                except ValueError:
                    continue
            size = (du_total(p) or 0) if os.path.isdir(p) and not os.path.islink(p) else os.lstat(p).st_blocks * 512
            out.append({"path": p, "size": size, "trash": mine})
    out.sort(key=lambda x: -x["size"])
    return out


def need_quit(apps):
    for a in apps:
        if a and app_running(a):
            return a
    return None


def find_item(cat, path):
    for i in cat["items"]:
        if i["path"] == path:
            return i
    return None


def do_action(body):
    cid = body.get("cat")
    if cid == "leftovers":
        cat = snapshot()["cats"]["leftovers"]
    else:
        with LOCK:
            cat = json.loads(json.dumps(STATE["cats"].get(cid))) if cid in STATE["cats"] else None
    if not cat:
        raise ValueError("Unknown category. Rescan first.")
    msg = ""
    rescan = {cid}
    if body.get("uninstall"):
        it = find_item(cat, body.get("path")) if cid == "apps" else None
        if not it or (it.get("owner") or {}).get("status") != "app":
            raise ValueError("That isn't an app from the last scan. Rescan first.")
        extra = [x["path"] for x in uninstall_plan(it["path"]) if x["trash"]]  # recomputed here, never from the client
        finder_trash([it["path"]] + extra)
        _IDX["t"] = 0  # so the next scan no longer counts the app as installed
        msg = "Moved %s and %d related item%s to the Trash" % (it["name"], len(extra), "" if len(extra) == 1 else "s")
        rescan |= {"trash", "caches"}
    elif body.get("path"):
        it = find_item(cat, body["path"])
        if not it or it["action"] == "none":
            raise ValueError("That item can't be cleaned from here.")
        q = need_quit([it.get("quit")])
        if q:
            return {"ok": False, "needs_quit": q}
        if it["action"] == "clear":
            errs = clear_contents(it["path"])
            msg = "Cleared %s" % it["name"] + (" (%d items were in use and skipped)" % errs if errs else "")
        elif it["action"] == "trash":
            trash([it["path"]])
            msg = "Moved %s to the Trash" % it["name"]
            rescan.add("trash")
    else:
        aid = body.get("action")
        if not any(a["id"] == aid for a in cat["actions"]):
            raise ValueError("Unknown action.")
        if aid.startswith("docker_"):
            cmd = {"docker_build": ["docker", "builder", "prune", "-af"],
                   "docker_images": ["docker", "image", "prune", "-af"],
                   "docker_containers": ["docker", "container", "prune", "-f"],
                   "docker_volumes": ["docker", "volume", "prune", "-af"]}[aid]
            r = run(cmd, timeout=900)
            if r.returncode != 0:
                raise RuntimeError(r.stderr.strip() or "docker failed")
            last = [l for l in r.stdout.splitlines() if l.strip()]
            msg = last[-1] if last else "Done"
            if re.search(r"reclaimed space:\s*0B", msg):
                msg = "Nothing to remove. Everything left is in use by your containers."
        elif aid in ("caches_all", "dev_safe"):
            errs = 0
            for it in cat["items"]:
                if it["action"] == "clear" and it["risk"] == "safe":
                    errs += clear_contents(it["path"])
            msg = "Caches cleared" + (" (%d items in use were skipped)" % errs if errs else "")
        elif aid == "downloads_installers":
            ps = [i["path"] for i in cat["items"] if i["path"] and i["path"].lower().endswith((".dmg", ".pkg"))]
            trash(ps)
            msg = "Moved %d installers to the Trash. Empty the Trash to free the space." % len(ps)
            rescan.add("trash")
        elif aid == "trash_empty":
            r = run(["osascript", "-e", 'tell application "Finder" to empty trash'], timeout=900)
            if r.returncode != 0:
                raise RuntimeError(r.stderr.strip() or "Finder couldn't empty the Trash")
            msg = "Trash emptied"
        elif aid == "open_fda":
            run(["open", "x-apple.systempreferences:com.apple.preference.security?Privacy_AllFiles"], timeout=10)
            msg = "System Settings opened. Turn Full Disk Access on, then quit and reopen Space Out."
        elif aid == "snapshots_thin":
            r = run(["tmutil", "thinlocalsnapshots", "/", "999999999999", "4"], timeout=600)
            msg = (r.stdout.strip().splitlines() or ["Done"])[-1] if r.returncode == 0 else (r.stderr.strip() or "tmutil failed")
    if cid == "leftovers":
        rescan = {"apps", "caches", "trash"}
    for r_ in rescan | {"system"}:
        threading.Thread(target=scan_one, args=(r_,), daemon=True).start()
    return {"ok": True, "message": msg}


def do_action_measured(body):
    before = disk()["free"]
    res = do_action(body)
    if res.get("ok"):
        # APFS frees space asynchronously; Docker's disk image shrinks even later
        waits = 20 if str(body.get("action", "")).startswith("docker_") else 2
        for _ in range(waits):
            time.sleep(1)
            if disk()["free"] - before > 100 * 1000 ** 2:
                time.sleep(1)
                break
        res["freed"] = max(disk()["free"] - before, 0)
    return res


QUITTABLE = {b[1] for b in BROWSERS} | {"Claude", "Codex"}
PROFILE_DIRS = {"Brave Browser": "BraveSoftware/Brave-Browser", "Google Chrome": "Google/Chrome",
                "Microsoft Edge": "Microsoft Edge", "Arc": "Arc/User Data"}


def restores_tabs(app):
    """True if the browser is set to reopen its tabs ("Continue where you left off")."""
    sub = PROFILE_DIRS.get(app)
    if not sub:
        return False
    try:
        with open(H("Library/Application Support", sub, "Default", "Preferences")) as f:
            return json.load(f).get("session", {}).get("restore_on_startup") == 1
    except Exception:
        return False


def quit_clean_reopen(body, app):
    """Runs in the background: the dashboard page may live inside the app being quit,
    so the whole sequence must not depend on the page staying open."""
    was_running = app_running(app)
    res = None
    try:
        if was_running:
            run(["osascript", "-e", 'quit app "%s"' % app], timeout=30)
            for _ in range(40):
                if not app_running(app):
                    break
                time.sleep(0.5)
            if app_running(app):
                res = {"ok": False, "error": "%s didn't quit (maybe a 'Quit with tabs open?' prompt). Close it and try again." % app}
        if res is None:
            time.sleep(1)  # let it finish writing files
            b = dict(body)
            b.pop("quit_first", None)
            res = do_action_measured(b)
            if res.get("needs_quit"):
                res = {"ok": False, "error": "%s is still running." % app}
    except Exception as e:
        res = {"ok": False, "error": str(e)}
    finally:
        if was_running:
            url = "http://127.0.0.1:%d/" % PORT
            # reopen the app; if it won't restore tabs by itself, bring the dashboard back explicitly
            # (not when the dashboard lives in the app window rather than in a browser tab)
            run(["open", "-a", app] + ([] if restores_tabs(app) or "--no-browser" in sys.argv else [url]), timeout=30)
        res = res or {"ok": False, "error": "Unknown error"}
        res["t"] = time.time()
        res["reopened"] = app if was_running else None
        with LOCK:
            STATE["last_result"] = res


# --------------------------------------------------------------------------- http

class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _host_ok(self):
        host = (self.headers.get("Host") or "").split(":")[0]
        return host in ("127.0.0.1", "localhost")

    def _authed(self):
        """Every API call needs the key. Who is kept out, and by what:
        - other machines: the server only listens on 127.0.0.1
        - web pages you visit: they can't read the key, can't send the X-Token header cross-site,
          and the Host / Origin checks stop DNS-rebinding and cross-site posts
        - other programs or users on this Mac: the page no longer contains the key (see index.html)"""
        port = self.server.server_address[1]
        origin = self.headers.get("Origin")
        return (self._host_ok()
                and origin in (None, "http://127.0.0.1:%d" % port, "http://localhost:%d" % port)
                and secrets.compare_digest((self.headers.get("X-Token") or "").encode(), TOKEN.encode()))

    def _send(self, code, body, ctype="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")  # no other page may embed the dashboard
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        try:
            self.wfile.write(data)
        except OSError:
            pass  # the page went away (e.g. its browser was quit) - nothing to do

    def do_GET(self):
        if not self._host_ok():
            return self._send(403, {"error": "bad host"})
        if self.path in ("/", "/index.html"):
            with open(os.path.join(APP_DIR, "index.html"), "rb") as f:
                html = f.read()  # holds no secret: the key reaches the page through the URL fragment
            return self._send(200, html, "text/html; charset=utf-8")
        if self.path == "/api/state":
            if not self._authed():  # file names and sizes are private too
                return self._send(403, {"error": "forbidden"})
            return self._send(200, snapshot())
        self._send(404, {"error": "not found"})

    def do_POST(self):
        if not self._authed():
            return self._send(403, {"error": "forbidden"})
        n = int(self.headers.get("Content-Length") or 0)
        if n > 1000 ** 2:
            return self._send(413, {"error": "too large"})
        try:
            body = json.loads(self.rfile.read(n) or b"{}")
        except ValueError:
            return self._send(400, {"error": "bad json"})
        try:
            if self.path == "/api/scan":
                cid = body.get("cat")
                if not cid:
                    scan_all()
                    return self._send(200, {"ok": True})
                ids = ["apps", "caches"] if cid == "leftovers" else [cid]  # leftovers is built from those two
                if any(x not in SCANNERS for x in ids):
                    raise ValueError("Unknown category")
                with LOCK:
                    STATE["scanning"].update(ids)  # so the page shows the spinner right away
                    _IDX["t"] = 0
                for x in ids:
                    threading.Thread(target=scan_one, args=(x,), daemon=True).start()
                return self._send(200, {"ok": True})
            if self.path == "/api/reveal":
                # Revealing is read-only, so any existing absolute path is fine.
                p = body.get("path", "")
                if not os.path.isabs(p) or not os.path.exists(p):
                    raise ValueError("That item doesn't exist anymore. Try Rescan.")
                r = run(["open", "-R", p], timeout=10)
                if r.returncode != 0:
                    raise RuntimeError(r.stderr.strip() or "Finder couldn't open it")
                return self._send(200, {"ok": True})
            if self.path == "/api/shutdown":
                threading.Thread(target=self.server.shutdown, daemon=True).start()
                return self._send(200, {"ok": True})
            if self.path == "/api/uninstall_preview":
                with LOCK:
                    it = find_item(STATE["cats"].get("apps") or {"items": []}, body.get("path"))
                    it = dict(it) if it else None
                if not it or (it.get("owner") or {}).get("status") != "app":
                    raise ValueError("That isn't an app from the last scan. Rescan first.")
                return self._send(200, {"ok": True, "name": it["name"], "size": it["size"],
                                        "items": uninstall_plan(it["path"])})
            if self.path == "/api/action":
                app = body.get("quit_first")
                if app:
                    if app not in QUITTABLE:
                        raise ValueError("Unknown app")
                    threading.Thread(target=quit_clean_reopen, args=(body, app), daemon=True).start()
                    return self._send(200, {"ok": True, "pending": True})
                return self._send(200, do_action_measured(body))
        except Exception as e:
            return self._send(200, {"ok": False, "error": str(e)})
        self._send(404, {"error": "not found"})


class Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def main():
    if os.geteuid() == 0:
        sys.exit("Don't run Space Out with sudo: it would clean root's files, not yours.")
    url = "http://127.0.0.1:%d/" % PORT
    try:
        srv = Server(("127.0.0.1", PORT), Handler)
    except OSError:
        print("Space Out already seems to be running at", url)
        if "--no-browser" not in sys.argv:
            webbrowser.open(url)
        sys.exit(3)  # the app window (macos/app.swift) reads this as "show the copy that is already running"
    scan_all()
    # macos/app.swift waits for this line: it proves the port is ours before any window is handed the key
    print("READY - Space Out running at %s  (Ctrl+C to stop)" % url, flush=True)
    if "--no-browser" not in sys.argv:
        # The browser gets the key through a private file, so it never shows up in a command line (`ps`).
        opener = os.path.join(DATA_DIR, "open.html")
        fd = os.open(opener, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write('<script>location.replace("%s#k=%s")</script>' % (url, TOKEN))
        threading.Timer(0.6, lambda: webbrowser.open("file://" + opener)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nBye!")


if __name__ == "__main__":
    main()
