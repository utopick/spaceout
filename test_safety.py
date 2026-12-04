"""Checks the delete guards. Run: python3 test_safety.py  (works in a temp folder, touches nothing real)"""
import os
import tempfile

import server

real_home = server.HOME
for bad in (real_home, real_home + "/Documents", real_home + "/Library/Caches", "/", "/etc/hosts",
            "/Applications/Safari.app", "/Library/Audio/x", real_home + "/../Shared/x"):
    try:
        server.check_path(bad)
    except ValueError:
        continue
    raise AssertionError("check_path allowed %s" % bad)

with tempfile.TemporaryDirectory() as tmp:
    tmp = os.path.realpath(tmp)
    home, outside = tmp + "/home", tmp + "/outside"
    os.makedirs(home + "/cache/sub")
    os.makedirs(outside)
    for f in (home + "/cache/a", home + "/cache/sub/b", outside + "/keep"):
        open(f, "w").close()
    os.symlink(outside, home + "/cache/link")   # a link inside the folder being cleared
    os.symlink(outside, home + "/linked")       # the folder being cleared is itself a link
    server.HOME = home
    real_roots = server.temp_roots
    server.temp_roots = lambda: []  # this fixture itself lives in the real temp folder
    try:
        assert server.clear_contents(home + "/cache") == 0
        assert os.listdir(home + "/cache") == [], "contents not cleared"
        assert os.path.exists(outside + "/keep"), "followed a symlink out of the folder"
        try:
            server.clear_contents(home + "/linked")
            raise AssertionError("cleared through a symlink that leaves home")
        except ValueError:
            pass
        assert os.path.exists(outside + "/keep")
    finally:
        server.HOME = real_home
        server.temp_roots = real_roots
# temp folders: only things you own inside them, never the folders themselves
with tempfile.TemporaryDirectory() as tmp:
    tmp = os.path.realpath(tmp)
    troot = tmp + "/tmproot"
    os.makedirs(troot + "/mine/sub")
    real_roots = server.temp_roots
    server.temp_roots = lambda: [troot]
    try:
        assert server.check_path(troot + "/mine") == troot + "/mine"
        for bad in (troot, troot + "/", tmp + "/elsewhere/x"):
            try:
                server.check_path(bad)
            except ValueError:
                continue
            raise AssertionError("check_path allowed %s" % bad)
        real_owned = server.owned_by_me
        server.owned_by_me = lambda p: False  # someone else's folder
        try:
            server.check_path(troot + "/mine")
            raise AssertionError("check_path allowed another user's temp folder")
        except ValueError:
            pass
        finally:
            server.owned_by_me = real_owned
        assert server.clear_contents(troot + "/mine") == 0 and os.listdir(troot + "/mine") == []
    finally:
        server.temp_roots = real_roots
# the real temp folders themselves are refused
for bad in server.temp_roots():
    try:
        server.check_path(bad)
    except ValueError:
        continue
    raise AssertionError("check_path allowed the temp folder %s" % bad)
# uninstall matching: exact bundle ID or exact app name only
m = lambda entry, folder: server.uninstall_match(entry, folder, "com.foo.app", {"foo"}, {"com.foo.app.other", "com.bar.x"})
for entry, folder in (("com.foo.app", "Containers"), ("com.foo.app.plist", "Preferences"),
                      ("com.foo.app.savedState", "Saved Application State"), ("com.foo.app.helper", "Caches"),
                      ("AB12CD34EF.com.foo.app", "Group Containers"), ("group.com.foo.app", "Group Containers"),
                      ("Foo", "Application Support"), ("foo", "Caches")):
    assert m(entry, folder), "should match: %s in %s" % (entry, folder)
for entry, folder in (("com.foo.application", "Caches"), ("com.foo", "Caches"), ("com.foo.app.other", "Containers"),
                      ("com.foo.app.other.plist", "Preferences"), ("com.bar.x", "Caches"), ("Foo Pro", "Application Support"),
                      ("Foo", "Preferences"), ("Mail", "Application Support"), ("FooBar", "Caches")):
    assert not m(entry, folder), "should NOT match: %s in %s" % (entry, folder)
for bad in ("/Applications/Safari.app", "/System/Applications/Mail.app", real_home + "/Documents/Fake.app", "/Applications"):
    try:
        server.uninstall_plan(bad)
    except ValueError:
        continue
    raise AssertionError("uninstall_plan accepted %s" % bad)
# API: nothing works without the key, and the page doesn't give the key away
import json
import threading
import urllib.error
import urllib.request

srv = server.Server(("127.0.0.1", 0), server.Handler)
threading.Thread(target=srv.serve_forever, daemon=True).start()
base = "http://127.0.0.1:%d" % srv.server_address[1]


def call(path, body=None, **headers):
    req = urllib.request.Request(base + path, None if body is None else json.dumps(body).encode(), headers)
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


good = {"X-Token": server.TOKEN}
status, page = call("/")
assert status == 200 and server.TOKEN.encode() not in page, "the page leaks the key"
assert call("/api/state")[0] == 403, "state readable without the key"
for name, headers in (("no key", {}), ("wrong key", {"X-Token": "0" * 32}),
                      ("foreign site", dict(good, Origin="https://evil.example")),
                      ("rebinding host", dict(good, Host="evil.example"))):
    assert call("/api/action", {"cat": "caches", "action": "caches_all"}, **headers)[0] == 403, "accepted: " + name
    assert call("/api/state", **headers)[0] == 403, "state readable: " + name
# the right key gets through (reveal of a missing path has no effect)
status, body = call("/api/reveal", {"path": "/nonexistent-space-out-test"}, **good)
assert status == 200 and json.loads(body)["ok"] is False
srv.shutdown()
print("ok")
