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
    def __init__(self, body: bytes, headers=None, status=200, cut_after=None):
        self._io = io.BytesIO(body)
        self.status = status
        self.headers = {"Content-Length": str(len(body)), **(headers or {})}
        self._cut = cut_after            # the connection dies after this many bytes
        self._pos = 0

    def read(self, n=-1):
        if self._cut is not None:
            if self._pos >= self._cut:
                raise ConnectionResetError("the connection was reset")
            n = self._cut - self._pos if n < 0 else min(n, self._cut - self._pos)
        data = self._io.read(n)
        self._pos += len(data)
        return data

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
        self.range_mode = "yes"      # yes | ignore (always 200) | 416
        self.ranges = []             # the Range header of every asset request
        self.cuts = []               # per asset request: cut the stream after N bytes (None = whole)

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
            body, rng = self.asset_bytes(), req.get_header("Range")
            self.ranges.append(rng)
            cut = self.cuts.pop(0) if self.cuts else None
            if rng and self.range_mode == "416":
                raise urllib.error.HTTPError(url, 416, "range not satisfiable", {}, None)
            if rng and self.range_mode == "yes":
                start = int(rng.split("=")[1].rstrip("-"))
                return FakeResponse(body[start:], {
                    "Content-Range": f"bytes {start}-{len(body) - 1}/{len(body)}"},
                    status=206, cut_after=cut)
            return FakeResponse(body, cut_after=cut)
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
    monkeypatch.setattr(updater, "RETRY_DELAY", 0)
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


def _age_attempt(gh, seconds=600):
    """Make the last hand-off look ``seconds`` old (a restart long after the close)."""
    path = gh.cache / "install_attempt.json"
    data = json.load(open(path))
    data["at"] = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(time.time() - seconds))
    json.dump(data, open(path, "w"))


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
    # next start (well after the hand-off): still the old version -> the install failed
    updater.reset_for_tests()
    _age_attempt(gh)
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


# ================================================================ automatic updates, round 2
# the periodic check, the resumed download, the install at the next start

PART = SETUP_NAME + ".part"


def _write_part(gh, upto, *, name=SETUP_NAME, size=None, sha=None, version="v0.6.0", data=None):
    """A partial download left by an interrupted earlier run."""
    body = gh.setup_bytes if data is None else data
    (gh.cache / (name + ".part")).write_bytes(body[:upto])
    json.dump({"name": name,
               "size": len(gh.setup_bytes) if size is None else size,
               "sha256": hashlib.sha256(gh.setup_bytes).hexdigest() if sha is None else sha,
               "version": version},
              open(gh.cache / (name + ".part.json"), "w"))


def _asset_requests(gh):
    return [u for u, _ in gh.requests if u.endswith("/dl/asset") or u.endswith("/asset/1")]


# ---------------------------------------------------------------- 1. the periodic check

def test_the_check_repeats_every_six_hours_while_the_app_is_open(gh):
    t0 = 1_000_000.0
    assert updater.loop_round(now=t0)["latest"] == "v0.6.0"       # the start-up round
    assert wait_download()["status"] == "ready"
    api = lambda: [1 for u, _ in gh.requests if u == updater.LATEST_URL]
    assert len(api()) == 1
    for dt in (60, 3600, 5 * 3600 + 59 * 60):                     # not yet due
        assert updater.loop_round(now=t0 + dt) is None
    assert len(api()) == 1
    assert updater.loop_round(now=t0 + 6 * 3600 + 1) is not None  # due: one cheap request
    sent = [inm for u, inm in gh.requests if u == updater.LATEST_URL]
    assert sent == [None, gh.etag]                                # the second one is a 304
    assert updater.state()["download"]["status"] == "ready"       # nothing downloaded twice


def test_a_release_published_while_the_app_is_open_is_downloaded(gh):
    t0 = 2_000_000.0
    updater.loop_round(now=t0)
    wait_download()
    gh.tag, gh.etag = "v0.7.0", 'W/"new"'
    gh.setup_bytes = b"MZ" + os.urandom(3000)
    assert updater.loop_round(now=t0 + 6 * 3600 + 1)["latest"] == "v0.7.0"
    assert wait_download()["status"] == "ready"
    pending = json.load(open(gh.cache / "pending.json"))
    assert pending["version"] == "v0.7.0"
    assert hashlib.sha256(open(pending["path"], "rb").read()).hexdigest() == pending["sha256"]


def test_the_periodic_check_respects_the_switch_and_a_rate_limit(gh):
    t0 = 3_000_000.0
    updater.set_auto(False)
    assert updater.loop_round(now=t0) is None and gh.requests == []        # auto off: nothing
    updater.set_auto(True)
    gh.mode = "limited"
    updater.loop_round(now=t0)                                             # learns the limit
    n = len(gh.requests)
    assert updater.loop_round(now=t0 + 7 * 3600 + 1) is None               # still blocked (30 min)
    assert len(gh.requests) == n
    assert updater.auto_state()["rate_limited_until"] > 0


def test_a_failed_check_is_tried_again_sooner_than_six_hours(gh):
    t0 = 4_000_000.0
    gh.mode = "offline"
    updater.loop_round(now=t0)
    n = len(gh.requests)
    assert updater.loop_round(now=t0 + 600) is None                        # too soon
    gh.mode = "ok"
    assert updater.loop_round(now=t0 + updater.RETRY_AFTER_ERROR + 1) is not None
    assert len(gh.requests) > n
    assert updater.state()["available"]
    wait_download()                                                        # no thread outlives the test


def test_the_loop_thread_waits_ticks_and_stops_with_the_exit(gh, monkeypatch):
    naps = []
    updater._startup_worker(delay=0, sleep=naps.append, rounds=3)
    assert naps == [0, updater.LOOP_TICK, updater.LOOP_TICK, updater.LOOP_TICK]
    assert [u for u, _ in gh.requests].count(updater.LATEST_URL) == 1      # 3 looks, one check
    wait_download()


def test_switching_auto_on_later_starts_the_loop(gh, monkeypatch):
    monkeypatch.setattr(updater.threading, "Thread", _Thread)
    _Thread.started.clear()
    updater.set_auto(False)
    assert updater.start_background("native") is False and _Thread.started == []
    updater.set_auto(True)
    assert _Thread.started == [updater._startup_worker]
    updater.set_auto(True)                                                 # not started twice
    assert len(_Thread.started) == 1


def test_a_flatpak_loop_only_checks(gh, monkeypatch):
    monkeypatch.setattr(updater, "in_flatpak", lambda: True)
    monkeypatch.setattr(updater, "can_self_update", lambda: False)
    assert updater.loop_round(now=5_000_000.0)["available"]
    assert _asset_requests(gh) == [] and updater.state()["download"]["status"] == "idle"


# ---------------------------------------------------------------- 2. resumed downloads

def test_an_interrupted_download_resumes_with_a_range_request(gh):
    gh.cuts = [1000]                                  # the first connection dies after 1000 bytes
    updater.auto_cycle()
    dl = wait_download()
    assert dl["status"] == "ready" and dl["resumed"] is True
    assert gh.ranges == [None, "bytes=1000-"]
    pending = json.load(open(gh.cache / "pending.json"))
    assert open(pending["path"], "rb").read() == gh.setup_bytes
    assert pending["verified"] is True
    assert not (gh.cache / PART).exists() and not (gh.cache / (PART + ".json")).exists()


def test_a_partial_from_an_earlier_run_is_continued(gh):
    _write_part(gh, 1500)
    updater.auto_cycle()
    assert wait_download()["status"] == "ready"
    assert gh.ranges == ["bytes=1500-"]
    assert open(json.load(open(gh.cache / "pending.json"))["path"], "rb").read() == gh.setup_bytes


def test_a_server_without_range_support_restarts_from_zero(gh):
    gh.range_mode = "ignore"
    _write_part(gh, 1500)
    updater.auto_cycle()
    assert wait_download()["status"] == "ready"
    assert open(json.load(open(gh.cache / "pending.json"))["path"], "rb").read() == gh.setup_bytes


def test_a_range_refusal_restarts_from_zero(gh):
    gh.range_mode = "416"
    _write_part(gh, 1500)
    updater.auto_cycle()
    assert wait_download()["status"] == "ready"
    assert gh.ranges[0] == "bytes=1500-" and gh.ranges[-1] is None


def test_a_partial_of_another_asset_is_not_continued(gh):
    _write_part(gh, 1500, size=len(gh.setup_bytes) + 1)          # described for another size
    updater.auto_cycle()
    assert wait_download()["status"] == "ready"
    assert gh.ranges == [None]                                   # started over, no Range


def test_a_damaged_partial_never_passes_the_checksum(gh):
    _write_part(gh, 1500, data=b"X" * 1500)                      # the right description, wrong bytes
    updater.auto_cycle()
    dl = wait_download()
    assert dl["status"] == "error" and "checksum" in dl["error"]
    assert not (gh.cache / "pending.json").exists()
    assert not (gh.cache / PART).exists()                        # wrong data does not stay
    assert not (gh.cache / SETUP_NAME).exists()
    assert updater.install_on_exit() is False and gh.started == []
    # ... and the same release is not downloaded again by itself
    n = len(_asset_requests(gh))
    assert updater.download_async(auto=True)["ok"] is False
    assert len(_asset_requests(gh)) == n


def test_a_partial_is_never_installed(gh, monkeypatch):
    gh.cuts = [300, 300, 300]                                    # every attempt is cut short
    updater.auto_cycle()
    dl = wait_download()
    assert dl["status"] == "error" and dl["attempt"] == updater.DOWNLOAD_ATTEMPTS
    assert (gh.cache / PART).exists() and not (gh.cache / "pending.json").exists()
    assert not (gh.cache / SETUP_NAME).exists()
    updater.reset_for_tests()
    assert updater.startup_install("native") is False
    assert updater.install_on_exit() is False
    assert updater.apply()["ok"] is False
    assert gh.started == []
    # the next check continues where it stopped
    updater.auto_cycle()
    assert wait_download()["status"] == "ready"
    assert gh.ranges[-1] == "bytes=900-"


def test_a_complete_partial_is_verified_without_a_request(gh):
    _write_part(gh, len(gh.setup_bytes))                         # killed right before the rename
    updater.auto_cycle()
    assert wait_download()["status"] == "ready"
    assert _asset_requests(gh) == []


def test_stale_partials_and_orphans_are_cleaned_up(gh, monkeypatch):
    old = time.time() - updater.STALE_PART_SECS - 10
    _write_part(gh, 100)                                          # fresh, for v0.6.0: kept
    _write_part(gh, 100, name="CodingStudioUni-0.5.0-windows-x64-setup.exe", version="v0.5.0")
    _write_part(gh, 100, name="CodingStudioUni-0.9.0-windows-x64-setup.exe", version="v0.9.0")
    os.utime(gh.cache / "CodingStudioUni-0.9.0-windows-x64-setup.exe.part", (old, old))
    (gh.cache / "nometa.exe.part").write_bytes(b"x")
    (gh.cache / "orphan.part.json").write_text("{}")
    (gh.cache / "CodingStudioUni-0.1.0-windows-x64-setup.exe").write_bytes(b"x")
    os.utime(gh.cache / "CodingStudioUni-0.1.0-windows-x64-setup.exe", (old, old))
    updater.clean_stale()
    left = sorted(os.listdir(gh.cache))
    assert PART in left and PART + ".json" in left
    for gone in ("CodingStudioUni-0.5.0-windows-x64-setup.exe.part", "CodingStudioUni-0.9.0-windows-x64-setup.exe.part",
                 "nometa.exe.part", "orphan.part.json", "CodingStudioUni-0.1.0-windows-x64-setup.exe"):
        assert gone not in left, gone


def test_a_new_download_drops_the_partial_of_another_release(gh):
    _write_part(gh, 100, name="CodingStudioUni-0.5.5-windows-x64-setup.exe", version="v0.5.5")
    updater.auto_cycle()
    assert wait_download()["status"] == "ready"
    assert "CodingStudioUni-0.5.5-windows-x64-setup.exe.part" not in os.listdir(gh.cache)


# ---------------------------------------------------------------- 3. install at the next start

def _new_process(gh):
    """The app was closed (or killed) and is started again: memory gone, files stay."""
    updater.reset_for_tests()


def test_a_parked_update_is_installed_at_the_next_start(gh):
    _ready(gh)                                       # downloaded; the app is then killed
    _new_process(gh)
    assert updater.startup_install("native") is True
    assert len(gh.started) == 1
    body = open(gh.started[0], encoding="utf-8").read()
    assert "/SILENT" in body and "/VERYSILENT" not in body       # a progress bar, someone is waiting
    assert 'start "" "%EXE%"' in body                            # and the new version is started
    assert f"PID eq {os.getpid()}" in body
    attempt = json.load(open(gh.cache / "install_attempt.json"))
    assert attempt["to"] == "v0.6.0" and attempt["via"] == "start"
    assert json.load(open(gh.cache / "check_cache.json"))["start_attempts"] == {"version": "v0.6.0", "n": 1}


def test_a_portable_copy_is_swapped_at_the_next_start_and_relaunched(gh, monkeypatch):
    monkeypatch.setattr(updater, "installed_with_setup", lambda: False)
    _zip_release(gh)
    _ready(gh)
    _new_process(gh)
    assert updater.startup_install("native") is True
    body = open(gh.started[0], encoding="utf-8").read()
    if sys.platform == "win32":
        assert 'start "" "%APP%' in body
    else:
        assert 'open "$APP"' in body


def test_the_start_install_stops_after_two_failures_and_falls_back_to_on_close(gh):
    _ready(gh)
    _new_process(gh)
    assert updater.startup_install("native") is True             # 1: the installer never ran
    _new_process(gh)
    _age_attempt(gh)
    assert updater.startup_install("native") is True             # 2: the old version again
    _new_process(gh)
    _age_attempt(gh)
    assert updater.startup_install("native") is False            # 3: the guard stops it
    assert len(gh.started) == 2
    auto = updater.auto_state()
    assert auto["ready"] and auto["on_close"]                    # still "installs on close"
    assert auto["start_install"]["gave_up"] is True and auto["start_install"]["reason"] == "gave_up"
    assert auto["failure"]["version"] == "v0.6.0" and "2 times" in auto["failure"]["message"]
    assert auto["phase"] == "ready_on_close"
    assert updater.install_on_exit() is True                     # the close still tries once more
    assert len(gh.started) == 3


def test_a_successful_start_install_leaves_nothing_behind(gh, monkeypatch):
    _ready(gh)
    pending = json.load(open(gh.cache / "pending.json"))
    _new_process(gh)
    assert updater.startup_install("native") is True
    monkeypatch.setattr(updater, "APP_VERSION", "0.6.0")         # the new build's first start
    _new_process(gh)
    assert updater.startup_install("native") is False
    auto = updater.auto_state()
    assert auto["installed"] == "v0.6.0" and not auto["ready"] and auto["failure"] is None
    assert not os.path.exists(pending["path"]) and not (gh.cache / "pending.json").exists()
    assert "start_attempts" not in json.load(open(gh.cache / "check_cache.json"))


def test_a_pending_update_the_app_already_has_is_cleaned_up_not_installed(gh, monkeypatch):
    _ready(gh)
    monkeypatch.setattr(updater, "APP_VERSION", "0.6.1")         # newer than the parked file
    _new_process(gh)
    assert updater.startup_install("native") is False
    assert not (gh.cache / "pending.json").exists() and gh.started == []


@pytest.mark.parametrize("why", ["auto_off", "other_instance", "admin", "unverified", "flatpak",
                                 "source_run", "env", "in_flight", "damaged", "no_pending"])
def test_the_start_install_does_not_run_when_it_must_not(gh, monkeypatch, why):
    _ready(gh)
    if why == "no_pending":
        os.remove(gh.cache / "pending.json")
    _new_process(gh)
    if why == "auto_off":
        updater.set_auto(False)
    elif why == "other_instance":
        monkeypatch.setattr(updater, "other_instances", lambda: [4242])
    elif why == "admin":
        monkeypatch.setattr(updater, "needs_admin", lambda: True)
    elif why == "unverified":
        p = json.load(open(gh.cache / "pending.json"))
        p["verified"] = False
        json.dump(p, open(gh.cache / "pending.json", "w"))
    elif why == "flatpak":
        monkeypatch.setattr(updater, "in_flatpak", lambda: True)
        monkeypatch.setattr(updater, "can_self_update", lambda: False)
    elif why == "source_run":
        monkeypatch.setattr(updater, "can_self_update", lambda: False)
    elif why == "env":
        monkeypatch.setenv("CODINGSTUDIO_NO_UPDATE_CHECK", "1")
    elif why == "in_flight":
        json.dump({"to": "v0.6.0", "from": CURRENT, "via": "close",
                   "at": time.strftime("%Y-%m-%dT%H:%M:%S")},
                  open(gh.cache / "install_attempt.json", "w"))
    elif why == "damaged":
        path = json.load(open(gh.cache / "pending.json"))["path"]
        raw = bytearray(open(path, "rb").read())
        raw[10] ^= 0xFF                                          # same size, different bytes
        open(path, "wb").write(bytes(raw))
    assert updater.startup_install("native") is False
    assert gh.started == []
    if why == "admin":
        assert updater.auto_state()["start_install"]["reason"] == "admin"
        assert updater.auto_state()["ready"] and not updater.auto_state()["on_close"]
    if why == "other_instance":
        assert updater.auto_state()["start_install"]["reason"] == "other_instance"
    if why == "damaged":
        assert not (gh.cache / "pending.json").exists()          # a file that no longer matches is dropped
    if why == "in_flight":
        assert (gh.cache / "install_attempt.json").exists()      # judged at the next start
        assert updater.auto_state()["failure"] is None


@pytest.mark.parametrize("mode", ["browser", "none", "server"])
def test_a_browser_or_server_start_never_installs(gh, mode):
    _ready(gh)
    _new_process(gh)
    assert updater.startup_install(mode) is False
    assert gh.started == [] and (gh.cache / "pending.json").exists()


def test_a_failed_hand_off_at_start_is_reported_and_counted(gh, monkeypatch):
    _ready(gh)
    _new_process(gh)
    monkeypatch.setattr(updater, "_start_detached", lambda script: False)
    assert updater.startup_install("native") is False            # the app starts normally
    auto = updater.auto_state()
    assert auto["failure"]["version"] == "v0.6.0" and auto["failure"]["via"] == "start"
    assert auto["start_install"]["attempts"] == 1


def test_a_hand_off_still_running_is_not_judged_or_repeated(gh):
    _ready(gh)
    assert updater.install_on_exit() is True                      # the close-install, a moment ago
    _new_process(gh)
    updater.reconcile()
    assert updater.auto_state()["in_flight"] is True and updater.auto_state()["failure"] is None
    assert updater.startup_install("native") is False and len(gh.started) == 1
    # the installer finished and wrote its result: now the old version means "failed"
    (gh.cache / "apply-update.result").write_text("exit=1")
    time.sleep(0.05)
    path = gh.cache / "install_attempt.json"
    data = json.load(open(path))
    data["at"] = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(time.time() - 5))
    json.dump(data, open(path, "w"))
    os.utime(gh.cache / "apply-update.result", None)
    _new_process(gh)
    updater.reconcile()
    assert updater.auto_state()["failure"]["version"] == "v0.6.0"


def test_the_app_entry_installs_before_the_server_binds():
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    text = open(os.path.join(here, "coding_web", "app.py"), encoding="utf-8").read()
    main = text[text.index("def main()"):]
    assert main.index("startup_install") < main.index("free_port(args.port)") < main.index("run_app(")
    assert main.index("startup_install") < main.index("_start_reopen()")


# ---------------------------------------------------------------- 4. what Settings shows

def test_the_state_carries_what_the_settings_view_draws(gh):
    assert updater.state()["auto"]["phase"] == "idle"
    updater.set_auto(False)
    assert updater.state()["auto"]["phase"] == "off"
    updater.set_auto(True)
    updater.loop_round(now=time.time())
    snap = wait_download() and updater.state()
    auto = snap["auto"]
    assert snap["last_ok_at"] > 0 and snap["checked_at"] > 0      # "last check"
    assert auto["phase"] == "ready_on_close" and auto["periodic_hours"] == 6.0
    assert auto["next_check_at"] > time.time()                    # "next automatic check"
    assert auto["start_install"] == {"attempts": 0, "max": 2, "reason": "", "gave_up": False}
    # after a restart the last check is still known
    updater.reset_for_tests()
    assert updater.state()["last_ok_at"] > 0 and updater.state()["checked_at"] > 0


def test_the_phase_shows_an_interrupted_download(gh):
    gh.cuts = [300, 300, 300]
    updater.auto_cycle()
    wait_download()
    assert updater.auto_state()["phase"] == "download_error"
    assert updater.state()["download"]["status"] == "error"


def test_the_settings_page_has_the_update_widgets():
    here = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "coding_web", "static")
    html = open(os.path.join(here, "index.html"), encoding="utf-8").read()
    js = open(os.path.join(here, "settings.js"), encoding="utf-8").read()
    for ident in ("st-update-when", "st-auto", "st-check", "st-install", "st-update-status"):
        assert f'id="{ident}"' in html
    assert "renderWhen" in js and "start_install" in js and "next_check_at" in js
