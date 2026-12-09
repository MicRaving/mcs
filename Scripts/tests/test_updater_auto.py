"""Automatic updates: start-up check, background download, install on close.

A fake GitHub (releases API, asset, SHA256SUMS) stands behind ``updater._urlopen``;
the hand-off to the installer / swap script is mocked, so nothing is installed
and no process is started.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import sys
import time
import urllib.error
import zipfile

import pytest

sys.path.insert(0, os.path.dirname(__file__))
import updater  # noqa: E402

CURRENT = "0.5.0"
SETUP_NAME = "CodingStudioUni-0.6.0-windows-x64-setup.exe"
ZIP_NAME = "CodingStudioUni-windows-x64.zip"


class FakeResponse:
    def __init__(self, body: bytes, headers=None):
        self._io = io.BytesIO(body)
        self.headers = {"Content-Length": str(len(body)), **(headers or {})}

    def read(self, n=-1):
        return self._io.read(n)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self._io.close()
        return False


class FakeGitHub:
    """The releases API and the asset downloads, with the options the tests need."""

    def __init__(self, tmp_path):
        self.setup_bytes = b"MZ" + os.urandom(2048)
        self.zip_bytes = b""
        self.tag = "v0.6.0"
        self.prerelease = False
        self.draft = False
        self.sums = "good"           # good | bad | none
        self.digest = ""             # "" | "good" | "bad"
        self.assets = "setup"        # setup | zip
        self.mode = "ok"             # ok | offline | limited | server_error
        self.etag = 'W/"abc"'
        self.requests = []           # (url, If-None-Match)
        self.size_lie = 0

    # ----- bodies
    def asset_bytes(self):
        return self.setup_bytes if self.assets == "setup" else self.zip_bytes

    def asset_name(self):
        return SETUP_NAME if self.assets == "setup" else ZIP_NAME

    def sums_text(self):
        digest = hashlib.sha256(self.asset_bytes()).hexdigest()
        if self.sums == "bad":
            digest = "0" * 64
        return (f"{digest}  {self.asset_name()}\n"
                f"{'1' * 64} *CodingStudioUni-macos-arm64.zip\n")

    def release(self):
        data = self.asset_bytes()
        asset = {"name": self.asset_name(), "size": len(data) + self.size_lie,
                 "url": "https://api.github.test/asset/1",
                 "browser_download_url": "https://github.test/dl/asset"}
        if self.digest:
            real = hashlib.sha256(data).hexdigest()
            asset["digest"] = "sha256:" + (real if self.digest == "good" else "f" * 64)
        assets = [asset]
        if self.sums != "none":
            assets.append({"name": "SHA256SUMS", "size": 10, "url": "https://api.github.test/sums/1",
                           "browser_download_url": "https://github.test/dl/SHA256SUMS"})
        return {"tag_name": self.tag, "name": self.tag, "html_url": "https://github.test/r",
                "published_at": "2026-12-09T00:00:00Z", "body": "notes",
                "prerelease": self.prerelease, "draft": self.draft, "assets": assets}

    # ----- the seam
    def urlopen(self, req, timeout):
        url = req.full_url
        self.requests.append((url, req.get_header("If-none-match")))
        if self.mode == "offline":
            raise urllib.error.URLError("no network")
        if url == updater.LATEST_URL:
            if self.mode == "limited":
                raise urllib.error.HTTPError(url, 403, "rate limit", {
                    "X-RateLimit-Remaining": "0",
                    "X-RateLimit-Reset": str(int(time.time()) + 1800)}, None)
            if self.mode == "server_error":
                raise urllib.error.HTTPError(url, 502, "bad gateway", {}, None)
            if req.get_header("If-none-match") == self.etag:
                raise urllib.error.HTTPError(url, 304, "not modified", {}, None)
            return FakeResponse(json.dumps(self.release()).encode(), {"ETag": self.etag})
        if url.endswith("SHA256SUMS") or url.endswith("/sums/1"):
            return FakeResponse(self.sums_text().encode())
        if url in ("https://github.test/dl/asset", "https://api.github.test/asset/1"):
            return FakeResponse(self.asset_bytes())
        raise urllib.error.HTTPError(url, 404, "not found", {}, None)


@pytest.fixture
def gh(tmp_path, monkeypatch):
    fake = FakeGitHub(tmp_path)
    cache = tmp_path / "cache"
    cache.mkdir()
    config = {}
    app_dir = tmp_path / "app"
    app_dir.mkdir()
    (app_dir / "CodingStudioUni.exe").write_bytes(b"old")
    started = []

    monkeypatch.setattr(updater, "_urlopen", fake.urlopen)
    monkeypatch.setattr(updater, "_updates_dir", lambda: str(cache))
    monkeypatch.setattr(updater, "APP_VERSION", CURRENT)
    monkeypatch.setattr(updater, "FROZEN", True)
    monkeypatch.setattr(updater, "load_config", lambda: dict(config))
    monkeypatch.setattr(updater, "save_config", lambda upd: config.update(upd))
    monkeypatch.setattr(updater, "platform_tag", lambda: "windows-x64")
    monkeypatch.setattr(updater, "can_self_update", lambda: True)
    monkeypatch.setattr(updater, "installed_with_setup", lambda: True)
    monkeypatch.setattr(updater, "needs_admin", lambda: False)
    monkeypatch.setattr(updater, "in_flatpak", lambda: False)
    monkeypatch.setattr(updater, "_app_target",
                        lambda: (str(app_dir), str(app_dir / "CodingStudioUni.exe")))
    # nothing is started, nothing is registered for the interpreter's exit
    monkeypatch.setattr(updater, "_start_detached", lambda script: started.append(script) or True)
    monkeypatch.setattr(updater.atexit, "register", lambda *a, **k: None)
    monkeypatch.delenv("CODINGSTUDIO_NO_UPDATE_CHECK", raising=False)
    monkeypatch.delenv("FLATPAK_ID", raising=False)
    updater.reset_for_tests()
    fake.cache = cache
    fake.config = config
    fake.app_dir = app_dir
    fake.started = started
    yield fake
    updater.reset_for_tests()


def wait_download(timeout=10):
    end = time.time() + timeout
    while time.time() < end:
        if updater.state()["download"]["status"] in ("ready", "error"):
            return updater.state()["download"]
        time.sleep(0.02)
    raise AssertionError("the download did not finish")


# ---------------------------------------------------------------- the happy path

def test_start_up_check_downloads_and_parks_a_verified_installer(gh):
    snap = updater.auto_cycle()
    assert snap["available"] and snap["latest"] == "v0.6.0"
    dl = wait_download()
    assert dl["status"] == "ready", dl
    pending = json.load(open(gh.cache / "pending.json"))
    assert pending["version"] == "v0.6.0" and pending["verified"] is True
    assert pending["installer"] is True
    assert hashlib.sha256(open(pending["path"], "rb").read()).hexdigest() == pending["sha256"]
    auto = updater.state()["auto"]
    assert auto["ready"] and auto["on_close"] and auto["version"] == "v0.6.0"
    # only the API request and the two downloads went out - no other host, no extra data
    assert {u.split("/")[2] for u, _ in gh.requests} <= {"api.github.com", "api.github.test", "github.test"}


def test_nothing_is_downloaded_when_the_release_is_not_newer(gh):
    gh.tag = "v0.5.0"
    snap = updater.auto_cycle()
    assert not snap["available"]
    assert [u for u, _ in gh.requests] == [updater.LATEST_URL]
    assert updater.state()["download"]["status"] == "idle"


@pytest.mark.parametrize("field,value", [("prerelease", True), ("draft", True)])
def test_prereleases_and_drafts_are_ignored(gh, field, value):
    setattr(gh, field, value)
    snap = updater.auto_cycle()
    assert not snap["available"]
    assert updater.download_async()["ok"] is False
    assert updater.state()["download"]["status"] == "idle"


def test_nightly_and_unparsable_tags_are_not_stable(gh):
    for tag in ("v0.6.0_003", "v0.6.0-rc1", "nightly"):
        updater.reset_for_tests()
        gh.tag = tag
        assert not updater.auto_cycle()["available"], tag


# ---------------------------------------------------------------- verification

def test_a_wrong_checksum_is_refused_and_leaves_no_file(gh):
    gh.sums = "bad"
    updater.auto_cycle()
    dl = wait_download()
    assert dl["status"] == "error" and "checksum" in dl["error"]
    assert not (gh.cache / "pending.json").exists()
    assert not [n for n in os.listdir(gh.cache) if n.endswith(".exe") or n.endswith(".part")]


def test_github_digest_is_used_when_there_is_no_checksum_asset(gh):
    gh.sums, gh.digest = "none", "good"
    updater.auto_cycle()
    assert wait_download()["status"] == "ready"
    assert json.load(open(gh.cache / "pending.json"))["verified"] is True


def test_a_wrong_digest_is_refused(gh):
    gh.sums, gh.digest = "none", "bad"
    updater.auto_cycle()
    assert wait_download()["status"] == "error"


def test_two_checksum_sources_that_disagree_are_an_error(gh):
    gh.sums, gh.digest = "good", "bad"
    updater.auto_cycle()
    dl = wait_download()
    assert dl["status"] == "error" and "disagree" in dl["error"]


def test_a_release_without_any_checksum_is_not_installed_by_itself(gh):
    gh.sums = "none"
    updater.auto_cycle()
    dl = wait_download()
    assert dl["status"] == "error" and "no checksum" in dl["error"]
    # a manual download from Settings is still possible, but is never installed on close
    updater.reset_for_tests()
    updater.check(force=True)
    assert updater.download_async()["started"] is True
    assert wait_download()["status"] == "ready"
    assert json.load(open(gh.cache / "pending.json"))["verified"] is False
    assert updater.install_on_exit() is False
    assert gh.started == []


def test_a_size_that_differs_from_the_release_is_refused(gh):
    gh.size_lie = 5
    updater.auto_cycle()
    dl = wait_download()
    assert dl["status"] == "error" and "bytes" in dl["error"]


# ---------------------------------------------------------------- GitHub limits, offline

def test_an_unchanged_release_is_a_304_that_reuses_the_cache(gh):
    updater.check(force=True)
    updater.check(force=True)
    sent = [inm for u, inm in gh.requests if u == updater.LATEST_URL]
    assert sent == [None, gh.etag]
    assert updater.state()["latest"] == "v0.6.0"


def test_a_rate_limit_is_remembered_and_not_hammered(gh):
    gh.mode = "limited"
    snap = updater.check(force=True)
    assert "limiting" in snap["error"]
    n = len(gh.requests)
    updater.check(force=True)
    assert len(gh.requests) == n            # still blocked: no second request
    cache = json.load(open(gh.cache / "check_cache.json"))
    assert cache["blocked_until"] > time.time()
    # ... and it survives a restart
    updater.reset_for_tests()
    updater.check(force=True)
    assert len(gh.requests) == n


def test_offline_and_server_errors_are_quiet(gh):
    for mode in ("offline", "server_error"):
        gh.mode = mode
        updater.reset_for_tests()
        snap = updater.auto_cycle()
        assert not snap["available"] and snap["error"]
    assert updater.state()["download"]["status"] == "idle"


def test_a_private_repository_says_so(gh, monkeypatch):
    def hidden(req, timeout):
        raise urllib.error.HTTPError(req.full_url, 404, "nf", {}, None)

    monkeypatch.setattr(updater, "_urlopen", hidden)
    assert "private" in updater.check(force=True)["error"]


# ---------------------------------------------------------------- when it runs at all

class _Thread:
    started = []

    def __init__(self, target=None, args=(), kwargs=None, name=None, daemon=None):
        self.target, self.args = target, args

    def start(self):
        _Thread.started.append(self.target)


def test_the_check_runs_only_in_a_desktop_window_and_never_blocks(gh, monkeypatch):
    monkeypatch.setattr(updater.threading, "Thread", _Thread)
    for mode in ("none", "browser"):
        _Thread.started.clear()
        assert updater.start_background(mode) is False
        assert _Thread.started == [] and gh.requests == []
        updater._maybe_auto_check()           # Settings opened in such a mode: still silent
        assert _Thread.started == [] and gh.requests == []
    assert updater.start_background("native") is True
    assert _Thread.started == [updater._startup_worker]
    assert gh.requests == []                  # the worker waits first; start returns at once


def test_opt_out_and_environment_switch_make_no_request(gh, monkeypatch):
    monkeypatch.setattr(updater.threading, "Thread", _Thread)
    _Thread.started.clear()
    updater.set_auto(False)
    assert updater.start_background("native") is False
    updater._maybe_auto_check()
    assert _Thread.started == [] and gh.requests == []
    updater.set_auto(True)
    monkeypatch.setenv("CODINGSTUDIO_NO_UPDATE_CHECK", "1")
    assert updater.start_background("native") is False


def test_auto_is_on_by_default(gh):
    assert updater.auto_enabled() is True
    assert updater.state()["auto"]["enabled"] is True


def test_a_flatpak_only_looks_and_says_how_to_update(gh, monkeypatch):
    monkeypatch.setattr(updater, "in_flatpak", lambda: True)
    monkeypatch.setattr(updater, "can_self_update", lambda: False)
    snap = updater.auto_cycle()
    assert snap["available"] and snap["auto"]["flatpak"] is True
    assert "flatpak update" in snap["note"]
    assert [u for u, _ in gh.requests] == [updater.LATEST_URL]
    assert updater.state()["download"]["status"] == "idle"
    assert updater.apply()["ok"] is False


# ---------------------------------------------------------------- on close

def _ready(gh):
    updater.auto_cycle()
    assert wait_download()["status"] == "ready"


def test_on_close_hands_the_installer_to_a_detached_script(gh):
    _ready(gh)
    assert updater.install_on_exit() is True
    assert len(gh.started) == 1
    body = open(gh.started[0], encoding="utf-8").read()
    assert "/VERYSILENT" in body and "/SUPPRESSMSGBOXES" in body and "/NORESTART" in body
    assert "setup.exe" in body
    # the script waits for THIS process to exit before it runs the installer
    assert f"PID eq {os.getpid()}" in body
    assert body.index("PID eq") < body.index("/VERYSILENT")
    # closing the app does not start it again; the owner's next start is a normal one
    assert 'start "" "%EXE%"' not in body
    attempt = json.load(open(gh.cache / "apply-update.cmd".replace("apply-update.cmd", "install_attempt.json")))
    assert attempt["to"] == "v0.6.0" and attempt["from"] == CURRENT
    assert updater.install_on_exit() is False       # once only


def test_restart_now_runs_a_visible_installer_and_relaunches(gh, monkeypatch):
    _ready(gh)
    quits = []
    monkeypatch.setattr(updater, "_quit", lambda: quits.append(1))

    class T:
        def __init__(self, delay, fn):
            self.fn = fn

        def start(self):
            self.fn()

    monkeypatch.setattr(updater.threading, "Timer", T)
    result = updater.apply()
    assert result["ok"] and result["restarting"] and quits == [1]
    body = open(gh.started[0], encoding="utf-8").read()
    assert "/SILENT" in body and "/VERYSILENT" not in body
    assert 'start "" "%EXE%"' in body


@pytest.mark.parametrize("why", ["off", "admin", "unverified", "other_instance", "no_update"])
def test_on_close_installs_nothing_when_it_must_not(gh, monkeypatch, why):
    if why == "no_update":
        assert updater.install_on_exit() is False
    else:
        _ready(gh)
        if why == "off":
            updater.set_auto(False)
        elif why == "admin":
            monkeypatch.setattr(updater, "needs_admin", lambda: True)
        elif why == "unverified":
            pending = json.load(open(gh.cache / "pending.json"))
            pending["verified"] = False
            json.dump(pending, open(gh.cache / "pending.json", "w"))
        elif why == "other_instance":
            monkeypatch.setattr(updater, "other_instances", lambda: [4242])
        assert updater.install_on_exit() is False
    assert gh.started == []


def test_restart_now_refuses_while_another_copy_runs(gh, monkeypatch):
    _ready(gh)
    monkeypatch.setattr(updater, "other_instances", lambda: [4242])
    result = updater.apply()
    assert result["ok"] is False and "another" in result["message"]
    assert gh.started == []


def test_a_failed_hand_off_keeps_the_old_version_and_is_reported(gh, monkeypatch):
    _ready(gh)
    monkeypatch.setattr(updater, "_start_detached", lambda script: False)
    assert updater.install_on_exit() is False
    failed = updater.auto_state()["failure"]
    assert failed["version"] == "v0.6.0"
    assert not (gh.cache / "install_attempt.json").exists()


def test_an_installer_that_did_not_run_is_shown_at_the_next_start(gh):
    _ready(gh)
    assert updater.install_on_exit() is True
    # next start: still the old version -> the install failed
    updater.reset_for_tests()
    updater.reconcile()
    failure = updater.auto_state()["failure"]
    assert failure and failure["version"] == "v0.6.0" and CURRENT in failure["message"]
    assert not (gh.cache / "install_attempt.json").exists()
    # the same version is not tried again by itself ...
    updater.check(force=True)
    assert updater.download_async(auto=True)["ok"] is False
    # ... but a newer release is
    gh.tag, gh.etag = "v0.6.1", 'W/"def"'
    updater.check(force=True)
    assert updater.auto_state()["failure"] is None
    assert updater.download_async(auto=True)["started"] is True
    assert wait_download()["status"] == "ready"


def test_a_successful_install_is_noted_and_cleans_up(gh, monkeypatch):
    _ready(gh)
    assert updater.install_on_exit() is True
    pending = json.load(open(gh.cache / "pending.json"))
    monkeypatch.setattr(updater, "APP_VERSION", "0.6.0")        # the new build's first start
    updater.reset_for_tests()
    updater.reconcile()
    auto = updater.auto_state()
    assert auto["installed"] == "v0.6.0" and auto["failure"] is None and not auto["ready"]
    assert not os.path.exists(pending["path"]) and not (gh.cache / "pending.json").exists()


def test_a_download_from_an_earlier_session_is_still_ready(gh):
    _ready(gh)
    updater.reset_for_tests()                 # the app was closed and started again
    assert updater.restore_pending()["version"] == "v0.6.0"
    assert updater.state()["download"]["status"] == "ready"


# ---------------------------------------------------------------- portable zip

def _zip_release(gh):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("CodingStudioUni/CodingStudioUni.exe", b"new")
        zf.writestr("CodingStudioUni/_internal/x.dll", b"x")
    gh.zip_bytes = buf.getvalue()
    gh.assets = "zip"


def test_a_portable_copy_is_unpacked_beside_the_app_and_swapped_on_close(gh, monkeypatch):
    monkeypatch.setattr(updater, "installed_with_setup", lambda: False)
    _zip_release(gh)
    updater.auto_cycle()
    assert wait_download()["status"] == "ready"
    pending = json.load(open(gh.cache / "pending.json"))
    assert pending["installer"] is False
    parked = pending["parked"]
    assert parked == str(gh.app_dir) + ".new" and os.path.isfile(os.path.join(parked, "CodingStudioUni.exe"))
    assert updater.install_on_exit() is True
    body = open(gh.started[0], encoding="utf-8").read()
    ext = ".cmd" if sys.platform == "win32" else ".sh"
    assert gh.started[0].endswith("apply-update" + ext)
    assert "OLD" in body and parked in body and str(gh.app_dir) in body
    # on close the swap does not restart the app
    assert ('start "" "%APP%' not in body) if sys.platform == "win32" else ('open "$APP"' not in body)


def test_a_zip_with_a_path_outside_the_folder_is_refused(gh, monkeypatch, tmp_path):
    monkeypatch.setattr(updater, "installed_with_setup", lambda: False)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("../evil.txt", b"x")
    gh.zip_bytes, gh.assets = buf.getvalue(), "zip"
    updater.auto_cycle()
    dl = wait_download()
    assert dl["status"] == "error" and "unsafe" in dl["error"]
    assert not (tmp_path / "evil.txt").exists()


# ---------------------------------------------------------------- two copies, locks

def test_only_one_running_copy_downloads(gh):
    lock = gh.cache / "download.lock"
    lock.write_text(str(os.getppid()))        # a live process of another copy
    assert updater._take_lock("download.lock") is False
    lock.write_text("999999999")              # a copy that died
    assert updater._take_lock("download.lock") is True
    updater._release_lock("download.lock")
    assert not lock.exists()


def test_running_copies_see_each_other(gh):
    updater.register_instance()
    inst = gh.cache / "instances"
    (inst / str(os.getppid())).write_text("1")
    (inst / "999999999").write_text("1")
    others = updater.other_instances()
    assert os.getppid() in others and 999999999 not in others and os.getpid() not in others


# ---------------------------------------------------------------- misc

def test_parse_checksums_reads_sha256sum_listings():
    text = ("%s  a.zip\n%s *b.exe\nnot a line\n" % ("a" * 64, "B" * 64))
    assert updater.parse_checksums(text) == {"a.zip": "a" * 64, "b.exe": "b" * 64}


def test_the_settings_route_saves_the_switch(gh):
    from app import app as flask_app

    client = flask_app.test_client()
    assert client.post("/api/update/settings", json={"auto": "yes"}).status_code == 400
    r = client.post("/api/update/settings", json={"auto": False})
    assert r.status_code == 200 and r.get_json()["auto"]["enabled"] is False
    assert gh.config["auto_update"] is False
    assert client.post("/api/update/settings", json={"auto": True}).get_json()["auto"]["enabled"] is True


def test_the_release_workflow_publishes_checksums():
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    text = open(os.path.join(root, ".github", "workflows", "build.yml"), encoding="utf-8").read()
    assert "SHA256SUMS" in text and "sha256sum" in text
