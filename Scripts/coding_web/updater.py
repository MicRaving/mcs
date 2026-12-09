"""In-app updates, adapted from the updater of the qcnext editor.

qcnext's updater is a Tauri shell plus signed delta hotpatches.  This app is a
PyInstaller bundle, so the shape is the same and the mechanism is simpler:

    check    -> the latest GitHub release of the repository
    download -> the asset for this platform, into temp/updates/, sha256-checked
    apply    -> unzip it, write a small swap script, quit; the script replaces
                the application folder and starts the new build

The version rules are qcnext's: ``X.Y.Z`` with an optional ``_NNN`` nightly
counter (``0.2.1_003`` sorts after ``0.2.1``), a ``v`` prefix is accepted, and
only a strictly newer release is offered.  There is one channel for now
(stable); the field is in the state so a nightly channel can be added without
touching the client.

Automatic updates (default on, ``auto_update`` in the app config):

    start    -> a few seconds after a desktop start (never in browser/server
                mode) the latest release is looked up; ``If-None-Match`` makes an
                unchanged answer free and a GitHub rate limit is remembered
    download -> a newer *stable* release is downloaded in the background,
                checked against its size and a SHA-256 (``SHA256SUMS`` asset, or
                GitHub's own asset digest) and parked ("ready")
    close    -> when the last app window is closed the installer / the folder
                swap is handed to a detached script that waits for this process
                to exit; "Restart now" does the same at once and starts the new
                version.  The old version stays if anything fails, and the next
                start says so.

Nothing here writes into a project: the download goes to the app's own temp
folder, and the swap only ever touches the application folder it runs from.
"""

import atexit
import hashlib
import json
import os
import platform as _platform
import re
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import zipfile

from studio_lib import APP_VERSION
from studio_state import FROZEN, S, load_config, log, save_config

#: The repository the releases come from.
REPO = "MicRaving/mcs"
RELEASES_URL = f"https://api.github.com/repos/{REPO}/releases"
LATEST_URL = RELEASES_URL + "/latest"
PAGE_URL = f"https://github.com/{REPO}/releases/latest"

#: A check is reused for this long, and refreshed at most this often.
CHECK_TTL = 10 * 60
#: The automatic check on boot runs at most once a day (qcnext's "daily" cadence).
AUTO_CHECK_EVERY = 24 * 60 * 60
#: Refuse absurd downloads (a release asset is ~150-180 MB).
MAX_ASSET_BYTES = 600 * 1024 * 1024
#: The app config key of "Install updates automatically" (default on).
AUTO_KEY = "auto_update"
#: The start-up check waits this long, so it never competes with the window.
STARTUP_DELAY = 4.0
#: The start-up check gives up after this long (it runs in a thread anyway).
AUTO_TIMEOUT = 6
#: GitHub allows 60 unauthenticated API calls an hour; the answer to a repeat
#: request with ``If-None-Match`` does not count against that.
RATE_FALLBACK = 3600
#: The release asset that lists "<sha256>  <file name>" for every other asset.
CHECKSUMS_ASSET = "SHA256SUMS"
#: Inno Setup switches: on close nobody is watching (very silent); on
#: "Restart now" a progress bar tells the user something is happening.
INSTALL_QUIET = "/VERYSILENT /SUPPRESSMSGBOXES /NORESTART /CLOSEAPPLICATIONS"
INSTALL_VISIBLE = "/SILENT /SUPPRESSMSGBOXES /NORESTART /CLOSEAPPLICATIONS"

_VERSION_RE = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)(?:_(\d{1,5}))?$")


def _tls_context():
    """The bundled CA context (see :mod:`online.tls`); None = platform default.

    A frozen macOS bundle has no trust store of its own: without this every
    HTTPS call (the update check included) failed with a certificate error.
    """
    try:
        from online import tls

        return tls.context()
    except Exception:                       # noqa: BLE001 - never block an update
        return None

def _urlopen(req, timeout):
    """The one network call (tests replace it with a fake GitHub)."""
    return urllib.request.urlopen(req, timeout=timeout, context=_tls_context())


class _RateLimited(Exception):
    """GitHub refused the request; ``until`` is when it may be asked again."""

    def __init__(self, until):
        super().__init__("rate limited")
        self.until = float(until)


_STATE = {
    "checked_at": 0.0,
    "result": None,          # the last successful check
    "error": "",
    "checking": False,
}
_LOCK = threading.Lock()

_DOWNLOAD = {
    "status": "idle",        # idle | downloading | ready | error
    "received": 0,
    "total": 0,
    "path": "",
    "error": "",
}
_DL_LOCK = threading.Lock()


# --------------------------------------------------------------------------- #
# versions
# --------------------------------------------------------------------------- #

def parse_version(text):
    """``X.Y.Z`` or ``X.Y.Z_NNN`` (with an optional ``v``) -> tuple, or None."""
    match = _VERSION_RE.match(str(text or "").strip())
    if not match:
        return None
    major, minor, patch, nightly = match.groups()
    return int(major), int(minor), int(patch), (int(nightly) if nightly else None)


def compare_versions(left, right):
    """-1 / 0 / +1, with a nightly of the same base sorting after its stable."""
    a, b = parse_version(left), parse_version(right)
    if a is None or b is None:
        return 0
    if a[:3] != b[:3]:
        return -1 if a[:3] < b[:3] else 1
    if a[3] == b[3]:
        return 0
    if a[3] is None:
        return -1
    if b[3] is None:
        return 1
    return -1 if a[3] < b[3] else 1


def is_newer(candidate, current):
    """Whether ``candidate`` is strictly newer than ``current``."""
    return compare_versions(candidate, current) > 0


# --------------------------------------------------------------------------- #
# the platform
# --------------------------------------------------------------------------- #

def platform_tag():
    """The asset suffix this build can install: ``windows-x64``, ``macos-arm64``…"""
    if sys.platform == "win32":
        return "windows-x64"
    if sys.platform == "darwin":
        machine = _platform.machine().lower()
        return "macos-arm64" if machine in ("arm64", "aarch64") else "macos-x86_64"
    return "linux-x64"


def in_flatpak():
    return bool(os.environ.get("FLATPAK_ID"))


def installed_with_setup():
    """Whether this copy was installed by the Windows (Inno Setup) installer.

    The installer leaves its uninstaller (``unins000.exe``) beside the exe.
    Such a copy usually sits under Program Files, where the folder swap would
    need admin rights, and the uninstaller keeps a file list the swap would
    invalidate - so it is updated by running the next installer instead.
    """
    if sys.platform != "win32" or not FROZEN:
        return False
    from studio_state import EXE_DIR

    try:
        return any(re.match(r"^unins\d{3}\.exe$", name, re.I)
                   for name in os.listdir(EXE_DIR))
    except OSError:
        return False


def can_self_update():
    """Only a frozen Windows/macOS build can replace itself.

    A Flatpak is updated by the system, and Linux has no zip release to swap in
    (the only Linux asset is the ``.flatpak``).
    """
    if in_flatpak() or not FROZEN:
        return False
    return sys.platform in ("win32", "darwin")


def _asset_matches(name, tag, installer=False):
    """Whether the release asset ``name`` belongs to this platform.

    The portable zips are ``CodingStudioUni-<tag>.zip``; the Windows installer
    carries the version in its name (``CodingStudioUni-0.2.1-windows-x64-setup.exe``).
    On macOS the zip is used even though a ``.dmg`` exists: the zip can be
    unpacked without mounting anything.
    """
    name = str(name or "")
    if installer:
        return bool(re.match(rf"^CodingStudioUni-.+-{re.escape(tag)}-setup\.exe$", name, re.I))
    ext = "flatpak" if tag.startswith("linux") else "zip"
    return name == f"CodingStudioUni-{tag}.{ext}"


# --------------------------------------------------------------------------- #
# talking to GitHub
# --------------------------------------------------------------------------- #

def _file(name):
    return os.path.join(_updates_dir(), name)


def _read_file(name):
    try:
        with open(_file(name), encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def _write_file(name, data):
    path = _file(name)
    try:
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=1)
        os.replace(tmp, path)
        return True
    except OSError as exc:
        log(f"update: {name} could not be written: {exc}")
        return False


def _remove_file(name):
    try:
        os.remove(_file(name))
    except OSError:
        pass


def _slim(release):
    """The fields of a release this app uses - what is cached beside the ETag."""
    keep = ("name", "size", "url", "browser_download_url", "digest")
    return {
        "tag_name": release.get("tag_name"), "name": release.get("name"),
        "html_url": release.get("html_url"), "published_at": release.get("published_at"),
        "body": str(release.get("body") or "")[:20000],
        "prerelease": bool(release.get("prerelease")), "draft": bool(release.get("draft")),
        "assets": [{k: a.get(k) for k in keep} for a in (release.get("assets") or [])],
    }


def _reset_time(headers):
    """When GitHub will answer again, from its rate-limit headers."""
    try:
        wait = headers.get("Retry-After")
        if wait:
            return time.time() + float(wait)
        reset = headers.get("X-RateLimit-Reset")
        if reset:
            return float(reset)
    except (TypeError, ValueError, AttributeError):
        pass
    return time.time() + RATE_FALLBACK


def _get_json(url, timeout=12):
    req = urllib.request.Request(url, headers={
        "Accept": "application/vnd.github+json",
        "User-Agent": f"CodingStudio/{APP_VERSION}",
    })
    with _urlopen(req, timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _fetch_latest(timeout=12):
    """The latest release (slimmed), asking GitHub as little as possible.

    The ETag of the last answer goes back as ``If-None-Match``: an unchanged
    release is a 304 that costs no rate limit.  A rate-limit answer is
    remembered across restarts, so a busy network is not asked again before
    the limit resets.
    """
    cache = _read_file("check_cache.json") or {}
    if float(cache.get("blocked_until") or 0) > time.time():
        raise _RateLimited(cache["blocked_until"])
    headers = {"Accept": "application/vnd.github+json",
               "User-Agent": f"CodingStudio/{APP_VERSION}"}
    if cache.get("etag") and cache.get("release"):
        headers["If-None-Match"] = cache["etag"]
    try:
        with _urlopen(urllib.request.Request(LATEST_URL, headers=headers), timeout) as resp:
            raw = json.loads(resp.read().decode("utf-8"))
            etag = str(resp.headers.get("ETag") or "")
    except urllib.error.HTTPError as exc:
        if exc.code == 304 and cache.get("release"):
            return cache["release"]
        limited = exc.code == 429 or (exc.code == 403 and (
            str(exc.headers.get("X-RateLimit-Remaining") or "") == "0"
            or exc.headers.get("Retry-After")))
        if limited:
            until = _reset_time(exc.headers)
            cache["blocked_until"] = until
            _write_file("check_cache.json", cache)
            raise _RateLimited(until) from exc
        raise
    slim = _slim(raw)
    _write_file("check_cache.json", {**cache, "etag": etag, "release": slim, "blocked_until": 0})
    return slim


def _release_summary(release):
    """The parts of a GitHub release this app uses."""
    tag = str(release.get("tag_name") or "").strip()
    assets = release.get("assets") or []
    tag_name = platform_tag()
    installer = installed_with_setup()
    asset = next((a for a in assets
                  if _asset_matches(a.get("name"), tag_name, installer)), None)
    digest = ""
    if asset:
        digest = str(asset.get("digest") or "")
    sums = next((a for a in assets if a.get("name") == CHECKSUMS_ASSET), None)
    return {
        "version": tag,
        "name": str(release.get("name") or tag),
        "page_url": str(release.get("html_url") or PAGE_URL),
        "published_at": str(release.get("published_at") or ""),
        "notes": str(release.get("body") or ""),
        "prerelease": bool(release.get("prerelease") or release.get("draft")),
        "platform": tag_name,
        "checksums": ({"name": sums.get("name"), "url": sums.get("browser_download_url"),
                       "api_url": sums.get("url") or ""} if sums else None),
        "installer": installer,
        "asset": ({
            "name": asset.get("name"),
            "size": int(asset.get("size") or 0),
            "url": asset.get("browser_download_url"),
            # the API route to the same bytes: github.com/.../releases/download
            # answers 5xx now and then while the API one still works
            "api_url": asset.get("url") or "",
            "sha256": digest.split(":", 1)[1] if digest.startswith("sha256:") else "",
        } if asset else None),
    }


def eligible(release):
    """Whether a release may be offered: a stable ``X.Y.Z``, never a pre-release.

    A nightly counter (``0.2.1_003``) is not stable either; a tag that does not
    parse (``v1.0-rc1``) is never newer than anything.
    """
    parsed = parse_version((release or {}).get("version"))
    return bool(parsed) and parsed[3] is None and not (release or {}).get("prerelease")


def check(force=False, timeout=12):
    """Look for a newer release.  Returns the state the view renders."""
    with _LOCK:
        fresh = time.time() - float(_STATE["checked_at"] or 0) < CHECK_TTL
        if not force and fresh and _STATE["result"] is not None:
            return state()
        if _STATE["checking"]:
            return state()
        _STATE["checking"] = True
    try:
        release = _release_summary(_fetch_latest(timeout))
        with _LOCK:
            _STATE["result"] = release
            _STATE["checked_at"] = time.time()
            _STATE["error"] = ""
    except _RateLimited as exc:
        when = time.strftime("%H:%M", time.localtime(exc.until))
        with _LOCK:
            _STATE["error"] = (f"GitHub is limiting requests from this network until "
                               f"about {when}; the app will ask again then")
            _STATE["checked_at"] = time.time()
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            message = ("no release is visible (none published yet, or the repository "
                       "is private)")
        elif exc.code in (403, 429):
            message = ("GitHub is limiting requests from this network; "
                       "try again in a few minutes")
        else:
            message = f"GitHub answered {exc.code}"
        with _LOCK:
            _STATE["error"] = message
            _STATE["checked_at"] = time.time()
    except Exception as exc:  # noqa: BLE001 - offline is normal, never fatal
        with _LOCK:
            _STATE["error"] = f"could not reach GitHub ({exc.__class__.__name__})"
            _STATE["checked_at"] = time.time()
    finally:
        with _LOCK:
            _STATE["checking"] = False
    return state()


def _maybe_auto_check():
    """Opening the Settings view: a check at most once a day, if auto is on.

    Only in a running desktop window: the browser and server modes make no
    automatic request at all.
    """
    if not _STARTED["native"] or not auto_enabled():
        return
    if time.time() - float(_STATE["checked_at"] or 0) < AUTO_CHECK_EVERY:
        return
    if _STATE["checking"]:
        return
    threading.Thread(target=check, args=(True,), daemon=True).start()


def state():
    """Everything the settings view needs to draw the update section."""
    with _LOCK:
        result = _STATE["result"]
        error = _STATE["error"]
        checking = _STATE["checking"]
        checked_at = _STATE["checked_at"]
    with _DL_LOCK:
        download = dict(_DOWNLOAD)

    latest = (result or {}).get("version") or ""
    available = bool(result and eligible(result) and is_newer(latest, APP_VERSION))
    asset = (result or {}).get("asset") if available else None
    if in_flatpak():
        note = ("This copy is installed as a Flatpak. Update it with "
                "`flatpak update` — the bundle is replaced by the system, not by the app.")
    elif not FROZEN:
        note = ("This is a source run, so the app cannot replace itself. "
                "Download the release for your platform instead.")
    elif not can_self_update():
        note = ("This build cannot replace itself. "
                "Download the release for your platform instead.")
    elif installed_with_setup():
        note = ("This copy was installed with the Windows installer: the update "
                "runs the new installer (silently when you close the app; an "
                "all-users install asks for administrator approval).")
    else:
        note = ""

    return {
        "current": APP_VERSION,
        "latest": latest,
        "available": available,
        "checked_at": checked_at,
        "checking": checking,
        "error": error,
        "frozen": bool(FROZEN),
        "platform": platform_tag(),
        "can_self_update": can_self_update(),
        "installer": installed_with_setup(),
        "note": note,
        "page_url": (result or {}).get("page_url") or PAGE_URL,
        "notes": (result or {}).get("notes") or "",
        "published_at": (result or {}).get("published_at") or "",
        "asset": asset,
        "download": download,
        "auto": auto_state(),
    }


# --------------------------------------------------------------------------- #
# downloading
# --------------------------------------------------------------------------- #

def _updates_dir():
    """The per-user download folder - never the project, never the app folder.

    It used to be ``<project>/temp/updates``.  Without a project the project
    *is* the app folder, so the staged build sat inside the folder the swap
    moves away (and the move of the staged build then failed); with a project
    the download landed in a research folder that is often cloud-synced.
    """
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()
    elif sys.platform == "darwin":
        base = os.path.expanduser("~/Library/Caches")
    else:
        base = os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache")
    path = os.path.join(base, "CodingStudio", "updates")
    try:
        os.makedirs(path, exist_ok=True)
    except OSError:
        path = os.path.join(S.TEMP, "updates")
        os.makedirs(path, exist_ok=True)
    return path


def download_async(auto=False):
    """Start the download in a thread (the view polls ``state``).

    ``auto`` is the background download after a start-up check: it refuses a
    release that publishes no checksum, and one the last install failed on.
    """
    with _LOCK:
        result = _STATE["result"]
    if not result:
        return {"ok": False, "error": "check for updates first"}
    asset = (result or {}).get("asset")
    if not asset or not asset.get("url"):
        return {"ok": False, "error": f"the release has no {platform_tag()} build"}
    if not eligible(result):
        return {"ok": False, "error": "that release is a pre-release"}
    if auto and ((_read_file("check_cache.json") or {}).get("failed") or {}).get("version") == result["version"]:
        return {"ok": False, "error": "the last install of this version failed"}
    pending = _load_pending()
    if pending and pending.get("version") == result["version"]:
        _mark_ready(pending)
        return {"ok": True, "started": False}
    if not _take_lock("download.lock"):
        return {"ok": True, "started": False}
    with _DL_LOCK:
        if _DOWNLOAD["status"] == "downloading":
            _release_lock("download.lock")
            return {"ok": True, "started": False}
        _DOWNLOAD.update({"status": "downloading", "received": 0,
                          "total": int(asset.get("size") or 0), "path": "",
                          "error": ""})
    threading.Thread(target=_download, args=(asset, result, auto), daemon=True).start()
    return {"ok": True, "started": True}


# --------------------------------------------------------------------------- #
# several running copies, and a lock so only one downloads
# --------------------------------------------------------------------------- #

def _pid_alive(pid):
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if sys.platform == "win32":
        try:
            import ctypes

            kernel = ctypes.windll.kernel32
            handle = kernel.OpenProcess(0x1000, False, pid)   # QUERY_LIMITED_INFORMATION
            if not handle:
                return False
            code = ctypes.c_ulong()
            ok = kernel.GetExitCodeProcess(handle, ctypes.byref(code))
            kernel.CloseHandle(handle)
            return bool(ok) and code.value == 259             # STILL_ACTIVE
        except Exception:  # noqa: BLE001
            return True
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except OSError:
        return True


def _take_lock(name):
    """Create ``name`` exclusively; a stale lock (its process is gone) is taken over."""
    path = _file(name)
    for _attempt in range(2):
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            with os.fdopen(fd, "w") as fh:
                fh.write(str(os.getpid()))
            return True
        except FileExistsError:
            try:
                with open(path, encoding="utf-8") as fh:
                    holder = fh.read().strip()
            except OSError:
                holder = ""
            if holder and holder != str(os.getpid()) and _pid_alive(holder):
                return False
            try:
                os.remove(path)
            except OSError:
                return False
        except OSError:
            return True        # a read-only cache folder must not stop the update
    return False


def _release_lock(name):
    try:
        with open(_file(name), encoding="utf-8") as fh:
            mine = fh.read().strip() == str(os.getpid())
        if mine:
            os.remove(_file(name))
    except OSError:
        pass


def _instances_dir():
    path = os.path.join(_updates_dir(), "instances")
    os.makedirs(path, exist_ok=True)
    return path


def register_instance():
    """Note this running copy; two copies must never update under each other."""
    try:
        folder = _instances_dir()
        for name in os.listdir(folder):
            if not _pid_alive(name):
                try:
                    os.remove(os.path.join(folder, name))
                except OSError:
                    pass
        with open(os.path.join(folder, str(os.getpid())), "w", encoding="utf-8") as fh:
            fh.write(str(int(time.time())))
    except OSError as exc:
        log(f"update: instance not registered: {exc}")
        return
    atexit.register(_unregister_instance)


def _unregister_instance():
    try:
        os.remove(os.path.join(_instances_dir(), str(os.getpid())))
    except OSError:
        pass


def other_instances():
    """PIDs of other running copies of the app."""
    try:
        names = os.listdir(_instances_dir())
    except OSError:
        return []
    return sorted(int(n) for n in names
                  if n.isdigit() and int(n) != os.getpid() and _pid_alive(n))


# --------------------------------------------------------------------------- #
# checksums
# --------------------------------------------------------------------------- #

def parse_checksums(text):
    """``{file name: sha256}`` from a ``sha256sum`` listing."""
    out = {}
    for line in str(text or "").splitlines():
        m = re.match(r"^([0-9a-fA-F]{64})\s+\*?(.+?)\s*$", line)
        if m:
            out[os.path.basename(m.group(2))] = m.group(1).lower()
    return out


def _read_small(asset, limit=1024 * 1024):
    with _open_asset(asset) as resp:
        data = resp.read(limit + 1)
    if len(data) > limit:
        raise ValueError("the checksum file is too large")
    return data.decode("utf-8", "replace")


def expected_sha256(asset, checksums):
    """The SHA-256 the asset must have: the release's SHA256SUMS, else GitHub's digest.

    Two sources that disagree are an error, not a choice.
    """
    listed = ""
    if checksums:
        listed = parse_checksums(_read_small({
            "url": checksums.get("url"), "api_url": checksums.get("api_url")})).get(
                os.path.basename(str(asset.get("name"))), "")
    digest = str(asset.get("sha256") or "").lower()
    if listed and digest and listed != digest:
        raise ValueError("the release's checksum sources disagree")
    return listed or digest


# --------------------------------------------------------------------------- #
# what is downloaded and waiting
# --------------------------------------------------------------------------- #

def _load_pending():
    """The verified download waiting to be installed, or None."""
    pending = _read_file("pending.json")
    if not pending or not is_newer(pending.get("version"), APP_VERSION):
        return None
    try:
        if os.stat(pending.get("path") or "").st_size != int(pending.get("size") or -1):
            return None
    except OSError:
        return None
    parked = pending.get("parked")
    if parked and not os.path.isdir(parked):
        return None
    return pending


def _mark_ready(pending):
    with _DL_LOCK:
        _DOWNLOAD.update({"status": "ready", "received": pending["size"],
                          "total": pending["size"], "path": pending["path"], "error": ""})


def _cleanup_pending():
    import shutil

    pending = _read_file("pending.json") or {}
    for key in ("path",):
        try:
            if pending.get(key):
                os.remove(pending[key])
        except OSError:
            pass
    if pending.get("parked"):
        shutil.rmtree(pending["parked"], ignore_errors=True)
    shutil.rmtree(os.path.join(_updates_dir(), "staged"), ignore_errors=True)
    _remove_file("pending.json")


_NOTE = {"installed": ""}
_STARTED = {"native": False}


def reconcile():
    """At start: did the last hand-off install?  Forget what is out of date.

    Before a hand-off ``install_attempt.json`` records the version aimed at.
    If this process is that version the install worked; if it is still older
    the install failed - the old version was kept, and the failure is shown
    (and the same version is not tried again by itself).
    """
    attempt = _read_file("install_attempt.json")
    if attempt:
        _remove_file("install_attempt.json")
        target = str(attempt.get("to") or "")
        cache = _read_file("check_cache.json") or {}
        if compare_versions(APP_VERSION, target) >= 0:
            _NOTE["installed"] = target
            cache.pop("failed", None)
            _write_file("check_cache.json", cache)
        else:
            cache["failed"] = {
                "version": target, "at": attempt.get("at") or "",
                "message": (f"The update to {target} did not install; version {APP_VERSION} "
                            f"is still in place. The installer's log is in {_updates_dir()}."),
            }
            _write_file("check_cache.json", cache)
            log(f"update: {cache['failed']['message']}")
    pending = _read_file("pending.json")
    if pending and compare_versions(APP_VERSION, pending.get("version")) >= 0:
        _cleanup_pending()


def restore_pending():
    """A download from an earlier session that is still good counts as ready."""
    pending = _load_pending()
    if pending:
        _mark_ready(pending)
    return pending


def auto_enabled():
    return bool(load_config().get(AUTO_KEY, True))


def set_auto(on):
    save_config({AUTO_KEY: bool(on)})
    return auto_enabled()


def needs_admin():
    """Whether installing needs an administrator (an all-users install)."""
    if sys.platform != "win32" or not installed_with_setup():
        return False
    from studio_state import EXE_DIR, _can_write_in

    return not _can_write_in(EXE_DIR)


def auto_state():
    """What the notice and the Settings checkbox show."""
    enabled = auto_enabled()
    pending = _load_pending()
    failed = ((_read_file("check_cache.json") or {}).get("failed")) or None
    with _LOCK:
        latest = (_STATE["result"] or {}).get("version") or ""
    if failed and latest and latest != failed.get("version") and is_newer(latest, failed["version"]):
        failed = None
    return {
        "enabled": enabled,
        "ready": bool(pending),
        "version": (pending or {}).get("version") or "",
        "on_close": bool(pending) and enabled and can_self_update() and not needs_admin(),
        "needs_admin": needs_admin(),
        "flatpak": in_flatpak(),
        "failure": failed,
        "installed": _NOTE["installed"],
        "other_instances": len(other_instances()),
    }


def start_background(mode="native"):
    """Called once when a desktop app starts: bookkeeping now, the check soon.

    Desktop windows only (``mode`` "native"): a headless server and the
    browser mode have no window whose closing could mean "install now", and a
    server must never update itself.  A source run cannot replace itself; a
    Flatpak only checks, so it can say "update with flatpak".
    """
    if mode != "native" or os.environ.get("CODINGSTUDIO_NO_UPDATE_CHECK"):
        return False
    _STARTED["native"] = True
    try:
        register_instance()
        reconcile()
        restore_pending()
    except Exception as exc:  # noqa: BLE001 - never block a start
        log(f"update: start-up bookkeeping failed: {exc}")
    atexit.register(install_on_exit)
    if not (can_self_update() or in_flatpak()) or not auto_enabled():
        return False
    threading.Thread(target=_startup_worker, name="update-check", daemon=True).start()
    return True


def _startup_worker(delay=STARTUP_DELAY):
    time.sleep(delay)
    try:
        auto_cycle()
    except Exception as exc:  # noqa: BLE001
        log(f"update: automatic check failed: {exc!r}")


def auto_cycle():
    """Check, and download in the background when a newer stable release exists."""
    snap = check(force=True, timeout=AUTO_TIMEOUT)
    if not snap["available"] or in_flatpak() or not can_self_update():
        return snap
    if not snap["asset"]:
        return snap
    download_async(auto=True)
    return snap


def _open_asset(asset):
    """Open the asset's bytes, trying every route GitHub offers.

    ``browser_download_url`` first; on a 5xx / network error (GitHub's download
    host returns 504 for stretches) the API asset URL, which redirects to the
    same storage.  Two attempts per route, then the last error is raised.
    """
    routes = [(asset.get("url"), {})]
    if asset.get("api_url"):
        routes.append((asset["api_url"], {"Accept": "application/octet-stream"}))
    last = None
    for url, extra in routes:
        if not url:
            continue
        for attempt in range(2):
            headers = {"User-Agent": f"CodingStudio/{APP_VERSION}", **extra}
            try:
                return _urlopen(urllib.request.Request(url, headers=headers), 30)
            except urllib.error.HTTPError as exc:
                last = exc
                if exc.code < 500 and exc.code != 429:
                    break          # 403/404: another attempt on this route is pointless
            except Exception as exc:  # noqa: BLE001 - timeouts, resets
                last = exc
            time.sleep(1.5)
    raise last or ValueError("the release asset has no download address")


def _download(asset, release=None, auto=False):
    release = release or {}
    target = os.path.join(_updates_dir(), os.path.basename(asset["name"]))
    part = target + ".part"
    digest = hashlib.sha256()
    received = 0
    try:
        # the checksum first: nothing is downloaded that cannot be verified
        expected = expected_sha256(asset, release.get("checksums"))
        if auto and not expected:
            raise ValueError("the release publishes no checksum, so it is not installed "
                             "automatically (install it from Settings if you trust it)")
        resp = _open_asset(asset)
        with resp, open(part, "wb") as fh:
            total = int(resp.headers.get("Content-Length") or asset.get("size") or 0)
            with _DL_LOCK:
                _DOWNLOAD["total"] = total
            while True:
                chunk = resp.read(256 * 1024)
                if not chunk:
                    break
                received += len(chunk)
                if received > MAX_ASSET_BYTES:
                    raise ValueError("the download is larger than any release asset")
                digest.update(chunk)
                fh.write(chunk)
                with _DL_LOCK:
                    _DOWNLOAD["received"] = received
        size = int(asset.get("size") or 0)
        if size and received != size:
            raise ValueError(f"the download is {received} bytes, the release says {size}")
        if expected and digest.hexdigest().lower() != expected:
            raise ValueError("the downloaded file does not match the release checksum")
        os.replace(part, target)
        parked = ""
        if not target.lower().endswith(".exe"):
            # unpack now, beside the app, so closing the app only has to swap
            parked = _stage(target, _app_target()[0])
            if isinstance(parked, dict):
                raise ValueError(parked["message"])
        pending = {"version": release.get("version") or "", "path": target, "size": received,
                   "sha256": digest.hexdigest().lower(), "installer": target.lower().endswith(".exe"),
                   "parked": parked, "verified": bool(expected),
                   "at": time.strftime("%Y-%m-%dT%H:%M:%S")}
        _write_file("pending.json", pending)
        _mark_ready(pending)
        log(f"update {pending['version']} downloaded and verified"
            + (" (automatic)" if auto else ""))
    except Exception as exc:  # noqa: BLE001
        log(f"update download failed: {exc}")
        try:
            if os.path.exists(part):
                os.remove(part)
        except OSError:
            pass
        with _DL_LOCK:
            _DOWNLOAD.update({"status": "error", "error": str(exc)})
    finally:
        _release_lock("download.lock")


# --------------------------------------------------------------------------- #
# applying
# --------------------------------------------------------------------------- #

def _app_target():
    """The path the update replaces, and the executable to start afterwards.

    Windows onedir: the folder holding the executable.  macOS: the ``.app``
    bundle around ``Contents/MacOS``.
    """
    from studio_state import EXE_DIR

    if sys.platform == "darwin":
        contents = os.path.dirname(EXE_DIR)              # .../Contents
        bundle = os.path.dirname(contents)               # .../X.app
        if bundle.endswith(".app"):
            return bundle, bundle
        return EXE_DIR, os.path.join(EXE_DIR, os.path.basename(sys.executable))
    # the running executable's own name, so a renamed build restarts itself
    return EXE_DIR, os.path.join(EXE_DIR, os.path.basename(sys.executable))


def _fail(message):
    log(f"update: {message}")
    return {"ok": False, "restarting": False, "message": message}


def _safe_extract(archive, staging):
    """Unpack ``archive`` into ``staging``, refusing anything outside it.

    macOS uses ``ditto``: the .app bundle holds symlinks and executable bits
    that :mod:`zipfile` drops (the swapped-in app would not start).
    """
    root = os.path.realpath(staging)
    with zipfile.ZipFile(archive) as zf:
        for member in zf.namelist():
            # a release asset comes from the network: no absolute paths, no
            # drive letters, no ``..`` - nothing may land outside staging
            target = os.path.realpath(os.path.join(root, member))
            if os.path.isabs(member) or (target != root
                                         and not target.startswith(root + os.sep)):
                raise ValueError(f"the archive contains an unsafe path: {member}")
        if sys.platform != "darwin":
            zf.extractall(root)
            return
    subprocess.run(["/usr/bin/ditto", "-x", "-k", archive, root], check=True,
                   capture_output=True)


def _handoff(pending, relaunch, quiet):
    """Write and start the detached script that installs ``pending`` after this exit.

    Returns ``(ok, message)``.  Nothing is replaced by this process.
    """
    target, exe = _app_target()
    path = pending["path"]
    if pending.get("installer") or path.lower().endswith(".exe"):
        script = _write_installer_script(path, exe, relaunch=relaunch, quiet=quiet)
    else:
        if installed_with_setup():
            return False, ("this copy was installed with the installer; "
                           "check for updates again to download the installer")
        if "/AppTranslocation/" in target:
            return False, ("macOS runs this copy from a read-only quarantine folder; "
                           "move CodingStudioUni.app to Applications and start it again")
        if sys.platform == "darwin" and target.startswith("/Volumes/"):
            return False, ("this copy runs from a mounted disk image; drag CodingStudioUni.app "
                           "into Applications first, then update from there")
        new_dir = pending.get("parked") if os.path.isdir(pending.get("parked") or "") else None
        if not new_dir:
            new_dir = _stage(path, target)
            if isinstance(new_dir, dict):
                return False, new_dir["message"]
        script = _write_swap_script(target, new_dir, exe, relaunch=relaunch)
    if not script:
        return False, "the update script could not be written"
    _write_file("install_attempt.json", {
        "to": pending.get("version") or "", "from": APP_VERSION,
        "at": time.strftime("%Y-%m-%dT%H:%M:%S")})
    if not _start_detached(script):
        _remove_file("install_attempt.json")
        return False, "the update script could not be started"
    return True, ""


def apply():
    """"Restart now": install the download at once and start the new version.

    Returns ``{"ok": bool, "message": str, "restarting": bool}``.  Nothing is
    replaced by this process: a small script waits for the app to exit, swaps
    the folder (or runs the Windows installer) and starts the new build, so a
    running executable is never overwritten on disk.
    """
    if not can_self_update():
        return {"ok": False, "restarting": False,
                "message": state()["note"] or "this copy cannot update itself"}
    with _DL_LOCK:
        download = dict(_DOWNLOAD)
    if download["status"] != "ready" or not download["path"]:
        return {"ok": False, "restarting": False, "message": "nothing has been downloaded"}
    others = other_instances()
    if others:
        return _fail("another CodingStudio window is open; close it first, because the "
                     "update closes every running copy")
    pending = _load_pending() or {"path": download["path"], "installer": False,
                                  "version": (_STATE["result"] or {}).get("version") or "",
                                  "parked": ""}
    ok, message = _handoff(pending, relaunch=True, quiet=False)
    if not ok:
        return _fail(message)
    threading.Timer(0.6, _quit).start()
    return {"ok": True, "restarting": True,
            "message": "the new version is being installed; the app will restart"}


_EXIT = {"done": False}


def install_on_exit():
    """On close: hand the waiting update to a detached script (once).

    Runs when the last window closes (and again, harmlessly, from ``atexit``).
    It installs only a verified download, only with "Install updates
    automatically" on, only when no other copy is running, and never when it
    would need an administrator's approval after the user has gone.  A failure
    keeps the old version and is reported at the next start.
    """
    if _EXIT["done"]:
        return False
    _EXIT["done"] = True
    try:
        if not auto_enabled() or not can_self_update():
            return False
        pending = _load_pending()
        if not pending or not pending.get("verified"):
            return False
        if needs_admin():
            log("update: ready, but installing needs administrator approval; "
                "left for 'Restart now'")
            return False
        if other_instances():
            log("update: another copy is still running; it installs when the last one closes")
            return False
        ok, message = _handoff(pending, relaunch=False, quiet=True)
        if not ok:
            log(f"update: not installed on close: {message}")
            cache = _read_file("check_cache.json") or {}
            cache["failed"] = {"version": pending.get("version"), "message": message,
                               "at": time.strftime("%Y-%m-%dT%H:%M:%S")}
            _write_file("check_cache.json", cache)
        else:
            log(f"update {pending.get('version')}: install handed over on close")
        return ok
    except Exception as exc:  # noqa: BLE001 - closing must never fail
        log(f"update: install on close failed: {exc!r}")
        return False


def _stage(archive, target):
    """Unpack the zip and park the new build beside ``target``.

    The new build has to be on the same volume as the app: a directory
    ``move`` across volumes fails, and the download folder is often on
    another drive than a portable copy.  Returns the parked path, or a
    failure dict.
    """
    import shutil

    staging = os.path.join(_updates_dir(), "staged")
    try:
        shutil.rmtree(staging, ignore_errors=True)
        os.makedirs(staging, exist_ok=True)
        _safe_extract(archive, staging)
    except Exception as exc:  # noqa: BLE001
        return _fail(f"the download could not be unpacked: {exc}")

    new_dir = os.path.join(staging, os.path.basename(target))
    if not os.path.isdir(new_dir):
        candidates = [os.path.join(staging, n) for n in os.listdir(staging)]
        want = ".app" if sys.platform == "darwin" else ""
        new_dir = next((c for c in candidates
                        if os.path.isdir(c) and c.endswith(want)), "")
    if not new_dir or not os.path.isdir(new_dir):
        return _fail("the archive does not contain the application")

    parked = target + ".new"
    try:
        shutil.rmtree(parked, ignore_errors=True)
        shutil.move(new_dir, parked)
    except Exception as exc:  # noqa: BLE001 - e.g. no write access beside the app
        return _fail(f"the new version could not be placed beside the app ({exc}); "
                     "move the app to a folder you can write to, or install the new "
                     "release by hand")
    return parked


def _cmd_quote(path):
    """A path for a ``set "VAR=..."`` line of a batch file.

    Inside double quotes ``&``, ``^`` and spaces are literal; only ``%`` is
    still expanded in a batch file and must be doubled.
    """
    return str(path).replace("%", "%%")


def _cmd_wait_lines():
    """Batch lines that wait until this very process has exited.

    Waiting on the PID, not the image name, so another running copy of the app
    (or a second build beside it) cannot keep the update waiting forever.
    """
    pid = os.getpid()
    return [
        "ping -n 3 127.0.0.1 >nul",
        ":wait",
        f'tasklist /FI "PID eq {pid}" /NH 2>nul | find " {pid} " >nul',
        "if not errorlevel 1 (",
        "  ping -n 2 127.0.0.1 >nul",
        "  goto wait",
        ")",
    ]


def _write_installer_script(installer, exe, relaunch=True, quiet=False):
    """Windows, installed copy: wait, run the installer silently, restart.

    ``start /wait`` goes through ShellExecute, so the installer's request for
    administrator rights shows the UAC prompt (a plain ``CreateProcess`` of an
    elevated program fails with error 740).  ``quiet`` (the on-close case)
    uses ``/VERYSILENT``; the installer's exit code is written beside its log.
    """
    folder = _updates_dir()
    path = os.path.join(folder, "apply-update.cmd")
    flags = INSTALL_QUIET if quiet else INSTALL_VISIBLE
    body = "\r\n".join([
        "@echo off",
        "setlocal",
        f'set "SETUP={_cmd_quote(installer)}"',
        f'set "EXE={_cmd_quote(exe)}"',
        f'set "LOG={_cmd_quote(os.path.join(folder, "apply-update.log"))}"',
        f'set "RES={_cmd_quote(os.path.join(folder, "apply-update.result"))}"',
        *_cmd_wait_lines(),
        # /LOG keeps Inno's own record, so a failed update can be diagnosed
        f'start "" /wait "%SETUP%" {flags} /LOG="%LOG%"',
        'echo exit=%errorlevel%> "%RES%"',
        *(['if exist "%EXE%" start "" "%EXE%"'] if relaunch else []),
        "",
    ])
    return _write_script(path, body)


def _write_swap_script(target, new_dir, exe, relaunch=True):
    """A script that waits for this process, swaps the folder and relaunches.

    Every move is checked: when the old folder cannot be moved away (a file is
    still locked) the new build is left parked and the old one restarted,
    instead of the new folder being moved *into* the old one.
    """
    folder = _updates_dir()
    if sys.platform == "win32":
        path = os.path.join(folder, "apply-update.cmd")
        name = os.path.basename(exe)
        body = "\r\n".join([
            "@echo off",
            "setlocal",
            f'set "NEW={_cmd_quote(new_dir)}"',
            f'set "APP={_cmd_quote(target)}"',
            'set "OLD=%APP%.old"',
            *_cmd_wait_lines(),
            'if exist "%OLD%" rmdir /s /q "%OLD%" 2>nul',
            'move "%APP%" "%OLD%" >nul || goto restart',
            'move "%NEW%" "%APP%" >nul || (move "%OLD%" "%APP%" >nul & goto restart)',
            'rmdir /s /q "%OLD%" 2>nul',
            ":restart",
            *([f'start "" "%APP%\\{_cmd_quote(name)}"'] if relaunch else []),
            "",
        ])
    else:
        import shlex

        path = os.path.join(folder, "apply-update.sh")
        body = "\n".join([
            "#!/bin/sh",
            "sleep 2",
            # the PID, not ``pgrep -f <name>``: the script's own command line
            # contains the app's name once the download folder is named after it
            f"while kill -0 {os.getpid()} 2>/dev/null; do sleep 1; done",
            f"APP={shlex.quote(target)}",
            f"NEW={shlex.quote(new_dir)}",
            'OLD="$APP.old"',
            'rm -rf "$OLD"',
            'if mv "$APP" "$OLD"; then',
            '  mv "$NEW" "$APP" || mv "$OLD" "$APP"',
            "fi",
            # a downloaded bundle keeps the quarantine flag macOS puts on it;
            # without this the replaced app can be refused on first launch
            'xattr -dr com.apple.quarantine "$APP" 2>/dev/null || true',
            *(['if [ -d "$APP" ]; then open "$APP"; else "$APP" & fi'] if relaunch else []),
            'rm -rf "$OLD"',
            "",
        ])
    return _write_script(path, body)


def _write_script(path, body):
    try:
        with open(path, "w", encoding="utf-8", newline="") as fh:
            fh.write(body)
        if sys.platform != "win32":
            os.chmod(path, 0o755)
        return path
    except OSError as exc:
        log(f"update script could not be written: {exc}")
        return ""


def _start_detached(script):
    """Start the update script so it outlives this process."""
    try:
        if sys.platform == "win32":
            # CREATE_NO_WINDOW gives cmd a hidden console its children
            # (ping, tasklist) inherit.  DETACHED_PROCESS would override it and
            # make every child open its own visible console window.
            flags = (getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                     | getattr(subprocess, "CREATE_NO_WINDOW", 0))
            breakaway = 0x01000000    # CREATE_BREAKAWAY_FROM_JOB
            args = ["cmd", "/c", script]
            try:
                # leave a job object that would kill its children with the app
                subprocess.Popen(args, close_fds=True, creationflags=flags | breakaway,
                                 cwd=os.path.dirname(script))
            except OSError:
                # the job forbids breakaway (access denied): start without it
                subprocess.Popen(args, close_fds=True, creationflags=flags,
                                 cwd=os.path.dirname(script))
        else:
            subprocess.Popen(["/bin/sh", script], start_new_session=True,
                             close_fds=True, cwd=os.path.dirname(script))
        return True
    except Exception as exc:  # noqa: BLE001
        log(f"the update script could not be started: {exc}")
        return False


def _quit():
    """Exit so the script can replace the folder.

    ``os._exit`` skips ``atexit``, so the open online project is closed first.
    """
    log("quitting for an update")
    try:
        from routes_online import shutdown

        shutdown()
    except Exception:  # noqa: BLE001
        pass
    os._exit(0)


def reset_for_tests():
    """Forget the cached check and download (used by the tests)."""
    with _LOCK:
        _STATE.update({"checked_at": 0.0, "result": None, "error": "", "checking": False})
    with _DL_LOCK:
        _DOWNLOAD.update({"status": "idle", "received": 0, "total": 0,
                          "path": "", "error": ""})
    _NOTE["installed"] = ""
    _EXIT["done"] = False
    _STARTED["native"] = False
