"""Does the Nextcloud desktop client on this computer already sync a project?

Read-only: the client's own config file (``nextcloud.cfg``) names its accounts
and the folders it keeps in sync.  Only the server URL, the user name and the
folder rows are looked at; every other line (tokens, proxy passwords) is
skipped unread.  Nothing here raises to its callers - "cannot tell" is the
same answer as "no".

``CODINGSTUDIO_NC_CLIENT_CFG`` names the file outright; ``none`` (or a missing
file) means "no client" - every test run sets it (``testing_guard.py``).
"""

from __future__ import annotations

import os
import re
import sys
import unicodedata
import urllib.parse

_ACCOUNT_KEY = re.compile(r"(\d+)\\(url|dav_user|webflow_user)$")
_FOLDER_KEY = re.compile(r"(\d+)\\((?:Folders|FoldersWithPlaceholders|Multifolders)\\[^\\]+)"
                         r"\\(localPath|targetPath|paused)$")
#: ``\xNN`` (Qt reads every hex digit that follows), another escape, or a quote
_ESCAPE = re.compile(r'\\x([0-9A-Fa-f]+)|\\(.)|"')
_SIMPLE = {"n": "\n", "r": "\r", "t": "\t", "a": "\a", "b": "\b", "f": "\f", "v": "\v", "0": "\0"}
_ACCOUNT_ROOT = re.compile(r"^(.*?)/remote\.php/dav/files/[^/]+(?:/(.*))?$")


def config_path() -> str | None:
    """The desktop client's config file, or None when there is none."""
    override = (os.environ.get("CODINGSTUDIO_NC_CLIENT_CFG") or "").strip()
    if override.lower() == "none":
        return None
    if override:
        path = override
    else:
        home = os.path.expanduser("~")
        if os.name == "nt":
            base = os.environ.get("APPDATA") or os.path.join(home, "AppData", "Roaming")
        elif sys.platform == "darwin":
            base = os.path.join(home, "Library", "Preferences")
        else:
            base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(home, ".config")
        path = os.path.join(base, "Nextcloud", "nextcloud.cfg")
    return path if os.path.isfile(path) else None


def _value(raw: str) -> str:
    """One Qt INI value: quotes dropped, ``\\xNN`` and the simple escapes decoded."""
    def one(m):
        if m.group(1):
            return chr(int(m.group(1), 16) & 0xFFFF)
        return _SIMPLE.get(m.group(2), m.group(2)) if m.group(2) else ""

    text = _ESCAPE.sub(one, raw.strip())
    # Qt escapes UTF-16 units: join the two halves of a character beyond U+FFFF
    return text.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace")


def _accounts(path: str) -> list[dict]:
    """``[{url, dav_user, webflow_user, folders: [{localPath, targetPath, paused}]}]``."""
    accounts: dict[str, dict] = {}
    section = ""
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            line = line.strip()
            if line.startswith("[") and line.endswith("]"):
                section = line[1:-1]
                continue
            key, eq, raw = line.partition("=")
            if section != "Accounts" or not eq:
                continue
            key = key.strip()
            m = _ACCOUNT_KEY.match(key)
            if m:
                accounts.setdefault(m.group(1), {"folders": {}})[m.group(2)] = _value(raw)
                continue
            m = _FOLDER_KEY.match(key)
            if m:
                folders = accounts.setdefault(m.group(1), {"folders": {}})["folders"]
                folders.setdefault(m.group(2), {})[m.group(3)] = _value(raw)
    return [dict(a, folders=list(a["folders"].values())) for a in accounts.values()]


def _place(url: str) -> tuple:
    """``(host, port, base path)``; http/https and their default ports are one."""
    u = urllib.parse.urlsplit(url if "://" in url else "https://" + url)
    port = None if u.port in (80, 443) else u.port
    return (u.hostname or "").lower(), port, _segments(urllib.parse.unquote(u.path))


def _segments(path: str) -> list[str]:
    return [unicodedata.normalize("NFC", p) for p in path.replace("\\", "/").split("/")
            if p not in ("", ".")]


def account_folder(root_url: str) -> tuple[str, str] | None:
    """``(server URL, folder in the account's files)`` of a WebDAV project root,
    or None when it is not a normal Nextcloud account root."""
    m = _ACCOUNT_ROOT.match((root_url or "").strip().rstrip("/"))
    return (m.group(1), urllib.parse.unquote(m.group(2) or "")) if m else None


def _is_project(path: str) -> bool:
    """Existence tests only: the files may be online-only placeholders."""
    return (os.path.isfile(os.path.join(path, "Project", "project.json"))
            or os.path.isdir(os.path.join(path, "Extraction")))


def synced_folder(url: str, username: str, folder: str) -> dict | None:
    """The local folder the desktop client keeps in sync with *folder* of
    *username*'s files on *url*: ``{"path", "paused"}``, or None."""
    try:
        cfg = config_path()
        place, want = _place(url or ""), _segments(folder or "")
        user = (username or "").strip().casefold()
        if not cfg or not place[0] or not user or ".." in want:
            return None
        found = []
        for account in _accounts(cfg):
            users = {(account.get(k) or "").casefold() for k in ("dav_user", "webflow_user")}
            if user not in users or _place(account.get("url") or "") != place:
                continue
            for row in account["folders"]:
                target = _segments(row.get("targetPath") or "/")
                if row.get("localPath") and want[:len(target)] == target:
                    found.append((len(target), row))
        for depth, row in sorted(found, key=lambda f: f[0], reverse=True):
            path = os.path.abspath(os.path.join(row["localPath"], *want[depth:]))
            if _is_project(path):
                return {"path": path, "paused": (row.get("paused") or "").lower() == "true"}
    except Exception:  # noqa: BLE001 - an unreadable config is "no client"
        pass
    return None
