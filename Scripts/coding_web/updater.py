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
    while open -> the check repeats every ``PERIODIC_EVERY`` (6 h) while the app
                stays open (``If-None-Match``: an unchanged release is free; a
                remembered rate limit is respected; the "auto" switch is read
                on every round, so switching it on later starts it)
    resume   -> an interrupted download keeps its ``.part`` file and continues
                with an HTTP ``Range`` request when the server supports it
                (else it starts over); a partial file is never installed - only
                a complete file whose size and SHA-256 match is parked
    close    -> when the last app window is closed the installer / the folder
                swap is handed to a detached script that waits for this process
                to exit; "Restart now" does the same at once and starts the new
                version.  The old version stays if anything fails, and the next
                start says so.
    next start -> if the close-install never ran (the app was killed, the
                machine shut down, the hand-off failed) a verified parked
                update is installed *at the start*, before the window and the
                server come up, and the new version is started
                (``startup_install``).  Guarded: at most ``MAX_START_ATTEMPTS``
                tries per version, never with another copy running, never when
                an installer would need administrator approval; after that the
                update stays "ready, installs on close" and Settings shows why.

Nothing here writes into a project: the download goes to the app's own temp
folder, and the swap only ever touches the application folder it runs from.
"""

import atexit
import hashlib
import http.client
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
#: While the app stays open the check repeats this often (cheap: ETag / 304).
PERIODIC_EVERY = 6 * 60 * 60
#: After a failed check or an interrupted download the next try is sooner.
RETRY_AFTER_ERROR = 30 * 60
#: How often the background loop looks at the clock and the switch.
LOOP_TICK = 60.0
#: Download attempts inside one background download (each resumes the partial).
DOWNLOAD_ATTEMPTS = 3
#: Pause between two attempts (times the attempt number); tests set it to 0.
RETRY_DELAY = 4.0
#: A leftover partial download older than this is deleted.
STALE_PART_SECS = 7 * 24 * 60 * 60
#: Install-at-start tries per version before it falls back to "on close".
MAX_START_ATTEMPTS = 2
#: A hand-off younger than this, with no result file yet, may still be running.
INFLIGHT_SECS = 120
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
    "resumed": False,        # this download continued a partial file
    "attempt": 0,            # 1..DOWNLOAD_ATTEMPTS inside one background download
    "auto": False,           # started by the background check, not by the user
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
    tmp = f"{path}.{threading.get_ident()}.tmp"
    exc = None
    # On Windows the replace fails while a reader (the Settings poll, another
    # thread) has the file open for a moment: try again briefly.
    for attempt in range(10):
        try:
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(data, fh, indent=1)
            os.replace(tmp, path)
            return True
        except OSError as err:
            exc = err
            time.sleep(0.02 * (attempt + 1))
    log(f"update: {name} could not be written: {exc}")
    try:
        os.remove(tmp)
    except OSError:
        pass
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


def _remember_checked(when):
    """Keep the time of the last successful check, so Settings shows it after a restart."""
    cache = _read_file("check_cache.json") or {}
    cache["last_checked_at"] = float(when)
    _write_file("check_cache.json", cache)


def _blocked_until():
    """When a remembered GitHub rate limit ends (0 = not blocked)."""
    until = float((_read_file("check_cache.json") or {}).get("blocked_until") or 0)
    return until if until > time.time() else 0.0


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
        _remember_checked(_STATE["checked_at"])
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
    # after a restart nothing was checked yet: show the last successful check
    last_ok = float((_read_file("check_cache.json") or {}).get("last_checked_at") or 0)
    checked_at = checked_at or last_ok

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
        "last_ok_at": last_ok,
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
    cache = _read_file("check_cache.json") or {}
    if auto and (cache.get("failed") or {}).get("version") == result["version"]:
        return {"ok": False, "error": "the last install of this version failed"}
    fatal = cache.get("download_fatal") or {}
    if auto and fatal.get("version") == result["version"] and fatal.get("etag") == (cache.get("etag") or ""):
        return {"ok": False, "error": "the last download of this release failed: "
                                     + str(fatal.get("message") or "")}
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
                          "error": "", "resumed": False, "attempt": 0,
                          "auto": bool(auto)})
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


def _cleanup_pending(keep=None):
    """Forget the parked download; ``keep`` is a file that must survive (the new one)."""
    import shutil

    pending = _read_file("pending.json") or {}
    for key in ("path",):
        try:
            if pending.get(key) and pending[key] != keep:
                os.remove(pending[key])
        except OSError:
            pass
    if pending.get("parked"):
        shutil.rmtree(pending["parked"], ignore_errors=True)
    shutil.rmtree(os.path.join(_updates_dir(), "staged"), ignore_errors=True)
    _remove_file("pending.json")


_NOTE = {"installed": "", "start": "", "in_flight": False}
_STARTED = {"native": False}
_BOOK = {"done": False}


def _attempt_in_flight(attempt):
    """Whether the hand-off ``attempt`` may still be running (installer / swap script).

    A hand-off a moment ago whose installer has not written its result file
    yet is probably still working: it must be neither judged as failed nor
    started a second time.
    """
    try:
        started = time.mktime(time.strptime(str(attempt.get("at") or ""), "%Y-%m-%dT%H:%M:%S"))
    except (ValueError, OverflowError):
        return False
    if time.time() - started > INFLIGHT_SECS:
        return False
    try:
        return os.path.getmtime(_file("apply-update.result")) < started
    except OSError:
        return True


def _start_attempts(version):
    """How many times an install at start was tried for ``version``."""
    rec = (_read_file("check_cache.json") or {}).get("start_attempts") or {}
    return int(rec.get("n") or 0) if rec.get("version") == version else 0


def _set_start_attempts(version, n):
    cache = _read_file("check_cache.json") or {}
    if n:
        cache["start_attempts"] = {"version": version, "n": int(n)}
    else:
        cache.pop("start_attempts", None)
    _write_file("check_cache.json", cache)


def reconcile():
    """At start: did the last hand-off install?  Forget what is out of date.

    Before a hand-off ``install_attempt.json`` records the version aimed at.
    If this process is that version the install worked; if it is still older
    the install failed - the old version was kept, and the failure is shown
    (and the same version is not tried again by itself).  A hand-off that is
    younger than ``INFLIGHT_SECS`` and has no result yet may still be running:
    it is left for the next start, and no second install is started over it.
    """
    attempt = _read_file("install_attempt.json")
    _NOTE["in_flight"] = False
    if attempt and compare_versions(APP_VERSION, str(attempt.get("to") or "")) < 0 \
            and _attempt_in_flight(attempt):
        _NOTE["in_flight"] = True
        log("update: an install hand-off is still running; judged at the next start")
        attempt = None
    if attempt:
        _remove_file("install_attempt.json")
        target = str(attempt.get("to") or "")
        cache = _read_file("check_cache.json") or {}
        if compare_versions(APP_VERSION, target) >= 0:
            _NOTE["installed"] = target
            cache.pop("failed", None)
            cache.pop("start_attempts", None)
            _write_file("check_cache.json", cache)
        else:
            tries = _start_attempts(target)
            message = (f"The update to {target} did not install; version {APP_VERSION} "
                       f"is still in place. The installer's log is in {_updates_dir()}.")
            if tries >= MAX_START_ATTEMPTS:
                message += (f" Installing at start was tried {tries} times and is not "
                            "repeated; it is tried once more when you close the app.")
            cache["failed"] = {"version": target, "at": attempt.get("at") or "",
                               "message": message, "via": attempt.get("via") or ""}
            _write_file("check_cache.json", cache)
            log(f"update: {message}")
    pending = _read_file("pending.json")
    if pending and compare_versions(APP_VERSION, pending.get("version")) >= 0:
        _cleanup_pending()
        _set_start_attempts("", 0)
    try:
        clean_stale()
    except Exception as exc:  # noqa: BLE001 - tidying must never block a start
        log(f"update: clean-up failed: {exc!r}")


def _bookkeeping():
    """Register this copy, reconcile the last hand-off, restore a parked download (once)."""
    if _BOOK["done"]:
        return
    _BOOK["done"] = True
    register_instance()
    reconcile()
    restore_pending()


def _pending_intact(pending):
    """Whether the parked file still is exactly what was verified (size and SHA-256)."""
    path = pending.get("path") or ""
    try:
        if os.stat(path).st_size != int(pending.get("size") or -1):
            return False
        want = str(pending.get("sha256") or "").lower()
        if not want:
            return False
        digest = hashlib.sha256()
        with open(path, "rb") as fh:
            while True:
                chunk = fh.read(1024 * 1024)
                if not chunk:
                    break
                digest.update(chunk)
        return digest.hexdigest() == want
    except OSError:
        return False


def startup_install(mode="native"):
    """At start, before the window and the server: install a parked update now.

    The close-install may never have run (the app was killed or crashed, the
    machine shut down, the hand-off failed).  A verified, newer, parked update
    is then installed at the next start instead of waiting for the next close:
    the hand-off script waits for this process to exit, installs and starts the
    new version.  Returns True when it was handed over - the caller must exit
    at once and not bring anything up.

    It does nothing (and says why in ``_NOTE["start"]``) when: not a desktop
    start; automatic installs are off; this copy cannot replace itself (source
    run, Flatpak); no verified download for a newer version waits; another copy
    runs; a hand-off from the last run may still be going; installing would
    need administrator approval (left for "Restart now" / the close); or this
    version was already tried ``MAX_START_ATTEMPTS`` times (loop guard).
    """
    _NOTE["start"] = ""
    if mode != "native" or os.environ.get("CODINGSTUDIO_NO_UPDATE_CHECK"):
        return False
    try:
        _bookkeeping()
        if not auto_enabled() or not can_self_update() or in_flatpak():
            return False
        pending = _load_pending()
        if not pending or not pending.get("verified"):
            return False
        version = str(pending.get("version") or "")
        if _NOTE["in_flight"]:
            _NOTE["start"] = "in_flight"
            return False
        if needs_admin():
            _NOTE["start"] = "admin"
            log("update: ready, but installing needs administrator approval; "
                "not installed silently at start")
            return False
        if other_instances():
            _NOTE["start"] = "other_instance"
            log("update: another copy is running; not installing at start")
            return False
        tries = _start_attempts(version)
        if tries >= MAX_START_ATTEMPTS:
            _NOTE["start"] = "gave_up"
            log(f"update {version}: install at start was tried {tries} times; "
                "left for the close of the app")
            return False
        if not _pending_intact(pending):
            _NOTE["start"] = "damaged"
            log("update: the parked download does not match its checksum any more; dropped")
            _cleanup_pending()
            return False
        _set_start_attempts(version, tries + 1)
        print(f"Installing update {version} - Coding Studio restarts in a moment...", flush=True)
        log(f"update {version}: installing at start (attempt {tries + 1} of {MAX_START_ATTEMPTS})")
        ok, message = _handoff(pending, relaunch=True, quiet=False, via="start")
        if not ok:
            log(f"update: not installed at start: {message}")
            cache = _read_file("check_cache.json") or {}
            cache["failed"] = {"version": version, "message": message, "via": "start",
                               "at": time.strftime("%Y-%m-%dT%H:%M:%S")}
            _write_file("check_cache.json", cache)
            return False
        _EXIT["done"] = True          # the hand-off is made; nothing more to do on exit
        return True
    except Exception as exc:  # noqa: BLE001 - an update problem never stops a start
        log(f"update: install at start failed: {exc!r}")
        return False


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
    if on and _STARTED["native"]:
        _ensure_worker()           # switched on while the app runs: the loop starts now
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
        checking = _STATE["checking"]
    with _DL_LOCK:
        dl_status = _DOWNLOAD["status"]
        dl_auto = _DOWNLOAD["auto"]
    if failed and latest and latest != failed.get("version") and is_newer(latest, failed["version"]):
        failed = None
    admin = needs_admin()
    on_close = bool(pending) and enabled and can_self_update() and not admin
    version = (pending or {}).get("version") or ""
    tries = _start_attempts(version) if version else 0
    if not enabled:
        phase = "off"
    elif dl_status == "downloading":
        phase = "downloading"
    elif checking:
        phase = "checking"
    elif pending and on_close:
        phase = "ready_on_close"
    elif pending:
        phase = "ready"
    elif dl_status == "error":
        phase = "download_error"
    elif failed:
        phase = "failed"
    else:
        phase = "idle"
    return {
        "enabled": enabled,
        "ready": bool(pending),
        "version": version,
        "on_close": on_close,
        "needs_admin": admin,
        "flatpak": in_flatpak(),
        "failure": failed,
        "installed": _NOTE["installed"],
        "other_instances": len(other_instances()),
        # the periodic loop: what Settings shows as "last check / next check"
        "phase": phase,
        "periodic_hours": PERIODIC_EVERY / 3600.0,
        "next_check_at": next_check_at() if enabled else 0,
        "rate_limited_until": _blocked_until(),
        "auto_download": bool(dl_auto),
        # install at the next start: attempts so far, and why it did not run
        "start_install": {"attempts": tries, "max": MAX_START_ATTEMPTS,
                          "reason": _NOTE["start"], "gave_up": tries >= MAX_START_ATTEMPTS},
        "in_flight": bool(_NOTE["in_flight"]),
    }


# --------------------------------------------------------------------------- #
# the background loop: a check at start, then every PERIODIC_EVERY while open
# --------------------------------------------------------------------------- #

_LOOP = {"thread": None, "last": 0.0, "retry": False}
_LOOP_LOCK = threading.Lock()


def _loop_interval():
    return RETRY_AFTER_ERROR if _LOOP["retry"] else PERIODIC_EVERY


def next_check_at():
    """When the loop looks again (0 = it has not run yet, or does not run)."""
    if not _LOOP["last"]:
        return 0.0
    return max(_LOOP["last"] + _loop_interval(), _blocked_until())


def _loop_due(now):
    if not _LOOP["last"]:
        return True                          # the first round, a few seconds after the start
    if _blocked_until():
        return False                         # a remembered rate limit: ask again after it
    return now - _LOOP["last"] >= _loop_interval()


def loop_round(now=None):
    """One look at the clock and the switch; runs a cycle when one is due.

    Returns the state snapshot when a check ran, else None.  Respects the
    "auto" switch on every call, so switching it off stops everything and
    switching it on again resumes without a restart.
    """
    now = time.time() if now is None else now
    if _EXIT["done"] or not auto_enabled() or not (can_self_update() or in_flatpak()):
        return None
    with _DL_LOCK:
        busy = _DOWNLOAD["status"] == "downloading"
        dl_error = _DOWNLOAD["status"] == "error"
    if busy or _STATE["checking"]:
        return None
    # a failed check or an interrupted download is tried again sooner
    _LOOP["retry"] = dl_error or bool(_STATE["error"])
    if not _loop_due(now):
        return None
    _LOOP["last"] = now
    return auto_cycle()


def _ensure_worker():
    """Start the background loop once (also when "auto" is switched on later)."""
    if not _STARTED["native"] or not (can_self_update() or in_flatpak()):
        return False
    with _LOOP_LOCK:
        thread = _LOOP["thread"]
        if thread is not None and getattr(thread, "is_alive", lambda: True)():
            return False
        thread = threading.Thread(target=_startup_worker, name="update-check", daemon=True)
        _LOOP["thread"] = thread
    thread.start()
    return True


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
        _bookkeeping()
    except Exception as exc:  # noqa: BLE001 - never block a start
        log(f"update: start-up bookkeeping failed: {exc}")
    atexit.register(install_on_exit)
    if not (can_self_update() or in_flatpak()) or not auto_enabled():
        return False
    return _ensure_worker()


def _startup_worker(delay=STARTUP_DELAY, sleep=time.sleep, rounds=None):
    """The loop thread: the first check after ``delay``, then one look a minute."""
    sleep(delay)
    done = 0
    while rounds is None or done < rounds:
        done += 1
        try:
            loop_round()
        except Exception as exc:  # noqa: BLE001
            log(f"update: automatic check failed: {exc!r}")
        if _EXIT["done"]:
            return
        sleep(LOOP_TICK)


def auto_cycle():
    """Check, and download in the background when a newer stable release exists."""
    snap = check(force=True, timeout=AUTO_TIMEOUT)
    if not snap["available"] or in_flatpak() or not can_self_update():
        return snap
    if not snap["asset"]:
        return snap
    download_async(auto=True)
    return snap


class _Incomplete(OSError):
    """The stream ended before the announced size; the partial file is kept."""


def _open_asset(asset, start=0):
    """Open the asset's bytes, trying every route GitHub offers.

    ``browser_download_url`` first; on a 5xx / network error (GitHub's download
    host returns 504 for stretches) the API asset URL, which redirects to the
    same storage.  Two attempts per route, then the last error is raised.
    ``start`` > 0 asks for the bytes from that offset (``Range``); the caller
    checks whether the server honoured it.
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
            if start > 0:
                headers["Range"] = f"bytes={int(start)}-"
            try:
                return _urlopen(urllib.request.Request(url, headers=headers), 30)
            except urllib.error.HTTPError as exc:
                last = exc
                if exc.code < 500 and exc.code != 429:
                    break          # 403/404/416: another attempt on this route is pointless
            except Exception as exc:  # noqa: BLE001 - timeouts, resets
                last = exc
            time.sleep(1.5)
    raise last or ValueError("the release asset has no download address")


def _http_status(resp):
    return int(getattr(resp, "status", None) or getattr(resp, "code", None) or 200)


def _range_start(resp):
    """The first byte of a ``Content-Range: bytes 100-999/1000`` answer, or -1."""
    try:
        text = str(resp.headers.get("Content-Range") or "")
        match = re.match(r"^\s*bytes\s+(\d+)-", text)
        return int(match.group(1)) if match else -1
    except (AttributeError, ValueError):
        return -1


def clean_stale(current_part=None):
    """Delete what an interrupted or superseded download left behind.

    A ``.part`` file goes when it has no description, belongs to a version this
    app already is (or is older than), is older than ``STALE_PART_SECS``, or is
    not ``current_part`` while another download starts.  A finished installer
    or zip that ``pending.json`` does not name goes after the same age.
    """
    folder = _updates_dir()
    now = time.time()
    pending_path = os.path.basename((_read_file("pending.json") or {}).get("path") or "")
    try:
        names = os.listdir(folder)
    except OSError:
        return
    for name in names:
        full = os.path.join(folder, name)
        try:
            age = now - os.stat(full).st_mtime
        except OSError:
            continue
        drop = False
        if name.endswith(".part"):
            meta = _read_file(name + ".json") or {}
            version = meta.get("version")
            drop = (not meta or age > STALE_PART_SECS
                    or (current_part is not None and name != current_part)
                    or (bool(version) and compare_versions(APP_VERSION, version) >= 0))
        elif name.endswith(".part.json"):
            drop = not os.path.exists(os.path.join(folder, name[:-len(".json")]))
        elif (name.lower().endswith((".exe", ".zip", ".flatpak"))
              and name != pending_path and age > STALE_PART_SECS):
            drop = True
        if drop:
            try:
                os.remove(full)
            except OSError:
                pass


def _drop_part(part):
    for path in (part, part + ".json"):
        try:
            os.remove(path)
        except OSError:
            pass


def _fetch_part(asset, release, part, expected):
    """One download attempt into ``part``, continuing a partial file when it can.

    Returns ``(bytes received in total, sha256 hex)``.  The partial is trusted
    only when its description (asset name, size, checksum) matches this asset;
    the whole file is hashed again at the end, so a damaged partial can never
    pass.  ``ValueError`` = the data is wrong (the caller deletes the partial);
    ``OSError``/``HTTPException`` = the connection failed (the partial stays).
    """
    size = int(asset.get("size") or 0)
    meta_name = os.path.basename(part) + ".json"
    want = {"name": asset.get("name"), "size": size, "sha256": expected or "",
            "version": release.get("version") or ""}
    have = 0
    if os.path.exists(part):
        meta = _read_file(meta_name) or {}
        have = os.path.getsize(part)
        same = all(meta.get(k) == want[k] for k in ("name", "size", "sha256"))
        if not same or have > (size or MAX_ASSET_BYTES):
            have = 0
    resp = None
    resumed = False
    if have and size and have == size:
        pass                                   # complete already: only verify it
    elif have:
        try:
            resp = _open_asset(asset, start=have)
        except urllib.error.HTTPError as exc:
            if exc.code != 416:
                raise
            have, resp = 0, _open_asset(asset)       # the partial does not fit: start over
        else:
            if _http_status(resp) == 206 and _range_start(resp) == have:
                resumed = True
            else:
                have = 0                       # no Range support: the body is the whole file
    else:
        resp = _open_asset(asset)
    _write_file(meta_name, want)

    digest = hashlib.sha256()
    received = have
    if have:
        with open(part, "rb") as old:          # the partial is part of the checksum
            while True:
                chunk = old.read(1024 * 1024)
                if not chunk:
                    break
                digest.update(chunk)
    with _DL_LOCK:
        _DOWNLOAD.update({"received": received, "resumed": bool(resumed or _DOWNLOAD["resumed"]),
                          "total": size or _DOWNLOAD["total"]})
    if resp is not None:
        with resp, open(part, "ab" if have else "wb") as fh:
            if not size:
                length = int(resp.headers.get("Content-Length") or 0)
                with _DL_LOCK:
                    _DOWNLOAD["total"] = have + length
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
    if size and received < size:
        raise _Incomplete(f"the download is {received} bytes, the release says {size}")
    if size and received > size:
        raise ValueError(f"the download is {received} bytes, the release says {size}")
    if expected and digest.hexdigest().lower() != expected:
        raise ValueError("the downloaded file does not match the release checksum")
    return received, digest.hexdigest().lower()


def _download(asset, release=None, auto=False):
    release = release or {}
    target = os.path.join(_updates_dir(), os.path.basename(asset["name"]))
    part = target + ".part"
    try:
        # the checksum first: nothing is downloaded that cannot be verified
        expected = expected_sha256(asset, release.get("checksums"))
        if auto and not expected:
            raise ValueError("the release publishes no checksum, so it is not installed "
                             "automatically (install it from Settings if you trust it)")
        clean_stale(current_part=os.path.basename(part))
        last = None
        for attempt in range(1, DOWNLOAD_ATTEMPTS + 1):
            with _DL_LOCK:
                _DOWNLOAD["attempt"] = attempt
            try:
                received, hexdigest = _fetch_part(asset, release, part, expected)
                last = None
                break
            except ValueError:
                raise                         # wrong data: no retry, the partial goes
            except (OSError, http.client.HTTPException) as exc:
                if (isinstance(exc, urllib.error.HTTPError) and exc.code < 500
                        and exc.code not in (416, 429)):
                    raise                     # the asset is gone / refused: retrying is pointless
                last = exc
                log(f"update download interrupted ({exc}); the partial file is kept")
                if attempt < DOWNLOAD_ATTEMPTS:
                    time.sleep(RETRY_DELAY * attempt)
        if last is not None:
            raise last
        os.replace(part, target)
        _drop_part(part)
        version = release.get("version") or ""
        old = _read_file("pending.json")
        if old and old.get("version") != version:
            _cleanup_pending(keep=target)     # a newer release replaces the parked one
        parked = ""
        if not target.lower().endswith(".exe"):
            # unpack now, beside the app, so closing the app only has to swap
            parked = _stage(target, _app_target()[0])
            if isinstance(parked, dict):
                try:
                    os.remove(target)
                except OSError:
                    pass
                raise ValueError(parked["message"])
        pending = {"version": version, "path": target, "size": received,
                   "sha256": hexdigest, "installer": target.lower().endswith(".exe"),
                   "parked": parked, "verified": bool(expected),
                   "at": time.strftime("%Y-%m-%dT%H:%M:%S")}
        _write_file("pending.json", pending)
        _mark_ready(pending)
        cache = _read_file("check_cache.json") or {}
        if cache.pop("download_fatal", None):
            _write_file("check_cache.json", cache)
        log(f"update {pending['version']} downloaded and verified"
            + (" (automatic)" if auto else ""))
    except Exception as exc:  # noqa: BLE001
        log(f"update download failed: {exc}")
        if isinstance(exc, ValueError):
            _drop_part(part)                  # wrong data never stays; a dropped connection does
            # the same release is not downloaded again by itself until GitHub's answer changes
            cache = _read_file("check_cache.json") or {}
            cache["download_fatal"] = {"version": release.get("version") or "",
                                       "etag": cache.get("etag") or "", "message": str(exc)}
            _write_file("check_cache.json", cache)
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


def _handoff(pending, relaunch, quiet, via=""):
    """Write and start the detached script that installs ``pending`` after this exit.

    ``via`` says who asked (``start`` / ``close`` / ``restart``); it is kept in
    the attempt record for the failure message.  Returns ``(ok, message)``.
    Nothing is replaced by this process.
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
    _remove_file("apply-update.result")        # a fresh run writes a fresh one
    _write_file("install_attempt.json", {
        "to": pending.get("version") or "", "from": APP_VERSION, "via": via,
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
    ok, message = _handoff(pending, relaunch=True, quiet=False, via="restart")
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
        if not _pending_intact(pending):
            log("update: the parked download does not match its checksum any more; "
                "not installed")
            _cleanup_pending()
            return False
        ok, message = _handoff(pending, relaunch=False, quiet=True, via="close")
        if not ok:
            log(f"update: not installed on close: {message}")
            cache = _read_file("check_cache.json") or {}
            cache["failed"] = {"version": pending.get("version"), "message": message,
                               "via": "close", "at": time.strftime("%Y-%m-%dT%H:%M:%S")}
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
                          "path": "", "error": "", "resumed": False, "attempt": 0,
                          "auto": False})
    _NOTE.update({"installed": "", "start": "", "in_flight": False})
    _EXIT["done"] = False
    _STARTED["native"] = False
    _BOOK["done"] = False
    _LOOP.update({"thread": None, "last": 0.0, "retry": False})
