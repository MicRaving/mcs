"""Author workspaces: authors of included papers see only their own papers.

Owner decisions of 2026-12-19: authors of included papers get a dedicated
invitation, see the Coding and Harmonization tabs for exactly the papers they
contributed to and suggest corrections - but run no analysis and see no other
paper.  The decisions: (1) the confinement is REAL, not an app-level hiding;
(2) the author starts from the SETTLED coding (``Extraction/<Key>.json``).

Why a separate folder.  The project's public share link reaches the whole
project folder: anyone holding its password reads everything through WebDAV, so
no rule inside the shared folder can keep one author from another author's
paper.  Hence every author gets a **workspace**: a sibling Nextcloud folder
``<project folder> - authors/<name>-<id>`` outside the project folder, with its
own public share link (own token, own password in the owner's keyring).  It is
a valid CodingStudio Nextcloud project of its own:

* ``Project/`` (``project.json``, ``scheme.json``, ``criteria.json``, bundles),
* ``.studio/members.json``: the owner (account) and the author (link member,
  role ``author``, a tag unique across the main project, tasks
  ``coding``/``harmonize`` - they only decide which tabs show),
* ``.studio/link.json`` (the share, never the password),
* for each chosen key ``Papers/``, ``Text/``, ``Supplements/``,
  ``Extraction/<Key>.json|md``, the ``Datasets/<Key>/`` products (no raw data
  and no AI-route twins) and the author's prefilled ``Codings/<Key> - <Tag>.json``
  (+ ``.md``), a copy of the settled coding.

The author joins with a normal invitation (``csinvite1.``) of that share.  What
the author writes - their tag files only (``protocol.OWNED_ONLY_ROLES``) - the
owner pulls into the main project with :meth:`AuthorShares.fetch`, where it
shows up in the Agreement tab against the canonical coding.

The registry is ``Project/authors.json`` of the main project (admin, owner
writes it, no password in it); see :meth:`NextcloudClient.update_authors`.
"""

from __future__ import annotations

import email.utils
import hashlib
import json
import os
import re
import tempfile
import time
import urllib.parse
import uuid

from online_shared import protocol
from online_shared.naming import pick_tag, slug_username

from . import invite as invite_mod
from . import sharelink
from .errors import BadRequestError, ForbiddenError, NotFoundError, OnlineError
from .mirror import atomic_write_bytes
from .nextcloud import (
    LINK_FILE,
    LOGIN_LINK,
    MEMBERS_FILE,
    STUDIO,
    _clean_member_row,
    _content_type,
    _iso,
    _json_bytes,
    _parse_json,
    new_invite_id,
)
from .webdav import DepthInfinityRefused, WebDAV, is_loopback

#: appended to the project folder's name: ``Studies/Proj`` -> ``Studies/Proj - authors``
WORKSPACE_SUFFIX = " - authors"
#: de-selected papers are MOVED here (inside the workspace; ``protocol`` excludes it
#: from every mirror, so the author's app never lists what was taken away)
REMOVED_DIR = "_removed"
#: what the workspace's copies were made from: ``{path: source token}``
SOURCE_STATE = f"{STUDIO}/author_source.json"

#: coder names ``/api/save`` refuses (routes_core.api_save): never handed out as a tag
RESERVED_TAGS = frozenset({"OG", "CONSENSUS", "ORIGINAL"})

STATUS_ACTIVE = "active"
STATUS_WITHDRAWN = "withdrawn"
STATUS_INCOMPLETE = "incomplete"

#: the parts of ``Project/`` an author's app needs to open the project.  The
#: compile inputs (``master_base.xlsx``, ``master_records.*``) carry other
#: papers' records and verdicts: never copied.
PROJECT_FILES = ("Project/project.json", "Project/scheme.json", "Project/criteria.json")
PROJECT_PREFIXES = ("Project/bundles/",)

#: the AI reliability routes' twins of a dataset product (``<Key> - harmonized - SB.csv``)
_AI_TWIN = re.compile(r" - (?:%s)(?:\.[^/.]+)+$" % "|".join(sorted(protocol.AI_ROUTE_TAGS)))

NO_FOLDER = ("Author invitations need the project folder to be a folder inside your own "
             "Nextcloud files (so the author workspaces can sit beside it, outside it). "
             "Open the project through your Nextcloud account and its folder.")
NO_OCS = ("The app cannot create a share link on this server, so an author workspace "
          "cannot be created from here.")


# ---------------------------------------------------------------------------
# where things are
# ---------------------------------------------------------------------------

def files_location(client) -> tuple[str, str]:
    """``(the WebDAV root of the owner's files, the project folder in them)``.

    A workspace is a SIBLING of the project folder, so both are derived from the
    account URL (``https://host/remote.php/dav/files/<user>/<folder>``).
    """
    root = str(getattr(client, "root_url", "") or "").rstrip("/")
    marker = "/remote.php/dav/files/"
    if marker not in root:
        raise BadRequestError(NO_FOLDER, 400, "bad_request")
    head, rest = root.split(marker, 1)
    user, _sep, folder = rest.partition("/")
    folder = urllib.parse.unquote(folder).strip("/")
    if not folder:
        raise BadRequestError(NO_FOLDER, 400, "bad_request")
    return f"{head}{marker}{user}", folder


def workspace_folder(project_folder: str, name: str, ident: str) -> str:
    slug = slug_username(name, limit=24).replace(".", "-")
    return f"{project_folder}{WORKSPACE_SUFFIX}/{slug}-{ident}"


def _quote(folder: str) -> str:
    return "/".join(urllib.parse.quote(part, safe="") for part in folder.strip("/").split("/") if part)


def workspace_dav(client, folder: str) -> WebDAV:
    """The owner's account, pointed at one workspace folder."""
    files_root, _project = files_location(client)
    url = f"{files_root}/{_quote(folder)}"
    return WebDAV(url, client.username, client.token or "", timeout=getattr(client, "timeout", 30.0),
                  allow_insecure_http=is_loopback(url))


def files_dav(client) -> WebDAV:
    """The owner's account, pointed at the root of their files (to make a sibling folder)."""
    files_root, _project = files_location(client)
    return WebDAV(files_root, client.username, client.token or "",
                  timeout=getattr(client, "timeout", 30.0), allow_insecure_http=is_loopback(files_root))


def _http_date_iso(value) -> str | None:
    if not value:
        return None
    try:
        dt = email.utils.parsedate_to_datetime(str(value))
    except (TypeError, ValueError):
        return None
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(dt.timestamp()))


# ---------------------------------------------------------------------------
# what is copied
# ---------------------------------------------------------------------------

def _is_ai_twin(rel: str) -> bool:
    return bool(_AI_TWIN.search(rel))


def key_paths(paths, keys) -> dict[str, list[str]]:
    """``{key: [project paths copied to a workspace]}`` for the chosen *keys*.

    Papers, extracted text and supplements; the settled ``Extraction/`` files;
    the ``Datasets/<Key>/`` products (``shared`` files: products and the
    harmonizer code - no raw data, no AI-route twins).  Nothing else belongs to
    a key that an author needs (other coders' ``Codings/`` never).
    """
    wanted = set(keys)
    out: dict[str, list[str]] = {k: [] for k in keys}
    for rel in paths:
        fc = protocol.classify(rel)
        if fc.kind == "excluded" or fc.key not in wanted:
            continue
        if rel.startswith(("Papers/", "Text/", "Supplements/", "Extraction/")):
            out[fc.key].append(rel)
        elif rel.startswith("Datasets/") and fc.kind == "shared" and not _is_ai_twin(rel):
            out[fc.key].append(rel)
    for rows in out.values():
        rows.sort()
    return out


def project_paths(paths) -> list[str]:
    return sorted(p for p in paths if p in PROJECT_FILES or p.startswith(PROJECT_PREFIXES))


# ---------------------------------------------------------------------------
# the owner's side
# ---------------------------------------------------------------------------

class AuthorShares:
    """Create, update, fetch from and withdraw the author workspaces of a project.

    *store* is the open :class:`~online.store.OnlineStore` of the owner,
    *client* its Nextcloud client, *ocs_factory* returns a fresh
    :class:`~online.sharelink.OcsClient` (the caller closes nothing: this class
    closes what it opens) and *fallback_dir* is where the link password's file
    fallback may live.
    """

    def __init__(self, store, client, ocs_factory, fallback_dir: str | None = None,
                 clock=time.time):
        self.store = store
        self.client = client
        self.ocs_factory = ocs_factory
        self.fallback_dir = fallback_dir
        self.clock = clock
        self.pid = client.project_id

    # -- helpers -----------------------------------------------------------------

    def _now(self) -> str:
        return _iso(self.clock()) or time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

    def _mirror(self):
        return self.store.mirror

    def _rows(self) -> list[dict]:
        return self.client.authors(self.pid)

    def _entry(self, aid: str) -> dict:
        for row in self._rows():
            if str(row.get("id")) == str(aid):
                return row
        raise NotFoundError("That author workspace is not in this project any more.", 404, "not_found")

    def _save(self, aid: str, **patch) -> dict:
        found: dict = {}

        def change(rows):
            for row in rows:
                if str(row.get("id")) == str(aid):
                    row.update(patch)
                    found.update(row)
            return rows

        self.client.update_authors(self.pid, change)
        return found

    def _live_paths(self) -> list[str]:
        """Every file of the project (manifest + local), without deletions."""
        mirror = self._mirror()
        with mirror.lock:
            paths = {p for p, r in mirror.remote.items() if r.get("hash") and not r.get("deleted")}
            paths |= set(mirror.heads)
        return sorted(paths)

    def _study_keys(self) -> set[str]:
        return set(self.store.list_keys())

    def _check_keys(self, keys) -> list[str]:
        out: list[str] = []
        for k in keys or ():
            k = str(k or "").strip()
            if k and k not in out:
                out.append(k)
        if not out:
            raise BadRequestError("Choose at least one paper for the author.", 400, "bad_request")
        known = self._study_keys()
        unknown = [k for k in out if k not in known]
        if unknown:
            raise BadRequestError("These papers are not in the project: " + ", ".join(unknown[:5])
                                  + (" ..." if len(unknown) > 5 else ""), 400, "bad_request")
        paths = set(self._live_paths())
        uncoded = [k for k in out if f"Extraction/{k}.json" not in paths]
        if uncoded:
            raise BadRequestError(
                "These papers have no settled coding (Extraction/<paper>.json) for the author "
                "to start from: " + ", ".join(uncoded[:5]) + (" ..." if len(uncoded) > 5 else ""),
                400, "bad_request")
        return out

    def _tag_for(self, name: str) -> str:
        """A tag nobody else holds: members, coding files, other authors, AI routes."""
        used = set(self.client.used_tags(self.pid))
        used |= {str(r.get("tag") or "") for r in self._rows()}
        # names the coding form refuses as a coder (the original coding / the settlement route)
        used |= RESERVED_TAGS
        return pick_tag(name, used)

    def _password(self, public_root: str) -> str | None:
        return sharelink.link_password(public_root, self.fallback_dir,
                                       use_keyring=self.store.use_keyring)

    # -- workspace plumbing -----------------------------------------------------------

    def _ws(self, entry: dict) -> WebDAV:
        return workspace_dav(self.client, entry["workspace"])

    @staticmethod
    def _makedirs(ws: WebDAV, rel: str, made: set) -> None:
        parent = rel.rpartition("/")[0]
        if parent and parent not in made:
            ws.makedirs(parent)
            made.add(parent)

    def _put(self, ws: WebDAV, rel: str, data, made: set) -> None:
        self._makedirs(ws, rel, made)
        ws.put(rel, data, content_type=_content_type(rel))

    def _read_source(self, rel: str) -> bytes:
        full = self._mirror().abspath(rel)
        if os.path.isfile(full):
            with open(full, "rb") as fh:
                return fh.read()
        return self.client.dav.get(rel)

    def _put_source(self, ws: WebDAV, rel: str, made: set) -> None:
        """Copy one project file to the workspace (streamed from the mirror or the share)."""
        full = self._mirror().abspath(rel)
        if os.path.isfile(full):
            with open(full, "rb") as fh:
                self._put(ws, rel, fh, made)
            return
        tmp_dir = os.path.join(self._mirror().studio, "author-tmp")
        os.makedirs(tmp_dir, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix="src-", suffix=".part", dir=tmp_dir)
        os.close(fd)
        try:
            self.client.dav.get(rel, dest=tmp)
            with open(tmp, "rb") as fh:
                self._put(ws, rel, fh, made)
        finally:
            try:
                os.unlink(tmp)
            except OSError:
                pass

    def _token(self, rel: str) -> str | None:
        """A fingerprint of the project's current version of *rel* (local copy first)."""
        full = self._mirror().abspath(rel)
        if os.path.isfile(full):
            return protocol.sha256_file(full)
        mirror = self._mirror()
        with mirror.lock:
            r = mirror.remote.get(rel) or {}
        return str(r.get("hash") or "") or None

    @staticmethod
    def _read_state(ws: WebDAV) -> dict:
        """``{"files": {path: source token}, "prefilled": {path: sha256 of the prefill}}``."""
        try:
            doc = _parse_json(ws.get(SOURCE_STATE), {})
        except NotFoundError:
            doc = {}
        doc = doc if isinstance(doc, dict) else {}
        return {"files": dict(doc.get("files") or {}), "prefilled": dict(doc.get("prefilled") or {})}

    @staticmethod
    def _write_state(ws: WebDAV, state: dict) -> None:
        ws.makedirs(STUDIO)
        ws.put(SOURCE_STATE, _json_bytes(state), content_type="application/json")

    @staticmethod
    def _list_names(ws: WebDAV, folder: str) -> list:
        try:
            rows = ws.propfind(folder, "1")
        except NotFoundError:
            return []
        return [r for r in rows if r.path.strip("/") != folder.strip("/")]

    def _walk(self, ws: WebDAV) -> list[str]:
        """Every file path of the workspace (infinity, else folder by folder)."""
        out: list[str] = []
        try:
            for prop in ws.propfind("", "infinity"):
                if not prop.is_dir and prop.path:
                    out.append(prop.path)
            return out
        except DepthInfinityRefused:
            pass
        stack = [""]
        while stack:
            folder = stack.pop()
            for prop in self._list_names(ws, folder):
                if prop.is_dir:
                    if prop.path.split("/")[0] not in (STUDIO, REMOVED_DIR):
                        stack.append(prop.path)
                else:
                    out.append(prop.path)
        return out

    # -- copying the papers ------------------------------------------------------------

    def _sync_files(self, ws: WebDAV, rels: list[str], state: dict, made: set) -> dict:
        """Copy the files whose current version differs from what the workspace holds."""
        copied = unchanged = 0
        for rel in rels:
            token = self._token(rel)
            if token and state.get(rel) == token:
                unchanged += 1
                continue
            self._put_source(ws, rel, made)
            if token:
                state[rel] = token
            copied += 1
        return {"copied": copied, "unchanged": unchanged}

    def _prefill(self, ws: WebDAV, entry: dict, keys, have: set, made: set, state: dict) -> int:
        """The author's own coding of each key (a copy of the settled coding), unless there is one.

        The sha256 of every prefill is kept in *state*: a file the author never changed
        is not a suggestion, and :meth:`fetch` leaves it where it is.
        """
        tag, n = entry["tag"], 0
        for key in keys:
            for ext in ("json", "md"):
                src = f"Extraction/{key}.{ext}"
                dst = f"Codings/{key} - {tag}.{ext}"
                if dst in have:
                    continue
                try:
                    data = self._read_source(src)
                except (NotFoundError, FileNotFoundError):
                    if ext == "json":
                        raise BadRequestError(
                            f"{key} has no settled coding (Extraction/{key}.json) to start from.",
                            400, "bad_request") from None
                    continue
                self._put(ws, dst, data, made)
                state["prefilled"][dst] = hashlib.sha256(data).hexdigest()
                have.add(dst)
                n += 1
        return n

    def _restore(self, ws: WebDAV, entry: dict, keys) -> int:
        """A paper that comes back gets the author's earlier files back (moved from ``_removed/``)."""
        n = 0
        folder = f"{REMOVED_DIR}/Codings"
        for prop in self._list_names(ws, folder):
            if prop.is_dir:
                continue
            rel = prop.path[len(REMOVED_DIR) + 1:]
            fc = protocol.classify(rel)
            if fc.kind == "owned" and fc.tag == entry["tag"] and fc.key in keys:
                made: set = set()
                self._makedirs(ws, rel, made)
                ws.move(prop.path, rel)
                n += 1
        return n

    def _remove_keys(self, ws: WebDAV, keys) -> int:
        """Move every workspace file of the de-selected *keys* to ``_removed/`` (nothing is deleted)."""
        if not keys:
            return 0
        gone, n, made, dirs = set(keys), 0, set(), set()
        for rel in self._walk(ws):
            if rel.split("/")[0] in (STUDIO, REMOVED_DIR, "Project"):
                continue
            fc = protocol.classify(rel)
            if fc.kind == "excluded" or fc.key not in gone:
                continue
            dst = f"{REMOVED_DIR}/{rel}"
            self._makedirs(ws, dst, made)
            ws.move(rel, dst)
            dirs.add(rel.rpartition("/")[0])
            n += 1
        for folder in sorted(dirs, key=len, reverse=True):       # a folder we emptied: tidy up
            if folder and folder.startswith("Datasets/") and not self._list_names(ws, folder):
                try:
                    ws.delete(folder)
                except OnlineError:
                    pass
        return n

    # -- the members file of the workspace ----------------------------------------------

    def _owner_row(self) -> dict:
        me = self.client._member()
        return {"username": self.client.username,
                "display_name": me.get("display_name") or self.client.username,
                "role": "owner", "tags": [], "tasks": list(protocol.TASKS)}

    def _write_members(self, ws: WebDAV, rows: list[dict]) -> None:
        ws.makedirs(STUDIO)
        ws.put(MEMBERS_FILE, _json_bytes({"members": [_clean_member_row(r) for r in rows]}),
               content_type="application/json")

    @staticmethod
    def _read_members(ws: WebDAV) -> list[dict]:
        raw = _parse_json(ws.get(MEMBERS_FILE), None)
        rows = raw.get("members") if isinstance(raw, dict) else raw
        return [dict(r) for r in (rows or []) if isinstance(r, dict)]

    def _author_row(self, entry: dict, ws: WebDAV) -> dict:
        for row in self._read_members(ws):
            if row.get("role") == protocol.AUTHOR_ROLE:
                return row
        raise NotFoundError("The workspace has lost its author row (.studio/members.json).",
                            404, "not_found")

    # -- the public API ------------------------------------------------------------------------

    def papers(self) -> list[str]:
        """The study keys an author can be given (they have a settled coding to start from)."""
        paths = set(self._live_paths())
        return sorted(k for k in self._study_keys() if f"Extraction/{k}.json" in paths)

    def entries(self) -> list[dict]:
        """The registry, each row with what the workspace says now (author's last change ...)."""
        out = []
        for row in self._rows():
            info = dict(row)
            info.update({"last_author_change": None, "author_files": 0, "error": None})
            try:
                ws = self._ws(row)
                latest, n = None, 0
                for prop in self._list_names(ws, "Codings"):
                    fc = protocol.classify(prop.path)
                    if prop.is_dir or fc.kind != "owned" or fc.tag != row.get("tag"):
                        continue
                    n += 1
                    when = _http_date_iso(prop.last_modified)
                    if when and (latest is None or when > latest):
                        latest = when
                info["last_author_change"], info["author_files"] = latest, n
            except OnlineError as exc:
                info["error"] = str(exc)
            out.append(info)
        return out

    def create(self, name: str, keys) -> dict:
        """A workspace for *name* with the papers *keys*: folder, share, copies, invitation."""
        self.client._require_admin("invite an author")
        files_root, project_folder = files_location(self.client)
        name = " ".join(str(name or "").split())
        if not name:
            raise BadRequestError("Type the author's name.", 400, "bad_request")
        keys = self._check_keys(keys)
        tag = self._tag_for(name)
        aid = uuid.uuid4().hex[:8]
        folder = workspace_folder(project_folder, name, aid)
        ws = workspace_dav(self.client, folder)

        ocs = self.ocs_factory()
        made_folder = False
        try:
            if not ocs.available():
                raise sharelink.ShareLinkUnavailable("ocs_unavailable", NO_OCS)
            files_dav(self.client).makedirs(folder)         # the share needs the folder to exist
            made_folder = True
            password = sharelink.random_password(24)
            share = ocs.create_share(folder, password)
        except Exception:
            if made_folder:
                self._drop_empty(ws)        # only the empty folder we have just made
            raise
        finally:
            ocs.close()
        ws.makedirs(STUDIO)
        public_root = sharelink.public_root_for(self.client.server_url, share["token"])
        sharelink.save_link_password(public_root, password, self.fallback_dir,
                                     use_keyring=self.store.use_keyring)

        owner = self._owner_row()
        taken = [owner["username"]] + [str(r.get("username") or "") for r in self._rows()]
        author = {"username": slug_username(name, taken), "display_name": name,
                  "role": protocol.AUTHOR_ROLE, "tags": [tag], "tasks": list(protocol.AUTHOR_TASKS),
                  "login": LOGIN_LINK, "invite_id": new_invite_id(), "revoked": False,
                  "invited_at": self._now()}
        link = {"share_id": share["share_id"], "token": share["token"],
                "public_root": public_root, "created_at": self._now()}
        entry = {"id": aid, "name": name, "tag": tag, "username": author["username"],
                 "keys": keys, "workspace": folder, "share_id": share["share_id"],
                 "created": self._now(), "status": STATUS_INCOMPLETE,
                 "last_fetch": None, "last_update": None}
        self._write_members(ws, [owner, author])
        ws.put(LINK_FILE, _json_bytes(link), content_type="application/json")
        self.client.update_authors(self.pid, lambda rows: rows + [entry])
        try:
            self._populate(ws, entry, keys)
        except Exception as exc:
            # the share and the registry entry exist: "Update papers" finishes the copy
            self._save(aid, status=STATUS_INCOMPLETE, error=str(exc)[:300])
            raise
        entry = self._save(aid, status=STATUS_ACTIVE, error=None, last_update=self._now())
        out = self._invitation(entry, ws)
        out["author"] = entry
        return out

    @staticmethod
    def _drop_empty(ws: WebDAV) -> None:
        try:
            if not [p for p in ws.propfind("", "1") if p.path]:
                ws.delete("")
        except OnlineError:
            pass

    def _populate(self, ws: WebDAV, entry: dict, keys, removed=()) -> dict:
        """Bring the workspace up to date with the project (idempotent)."""
        paths = self._live_paths()
        state = self._read_state(ws)
        made: set = set()
        moved = self._remove_keys(ws, removed)
        restored = self._restore(ws, entry, set(keys))
        have = {f"Codings/{r.path.rpartition('/')[2]}" for r in self._list_names(ws, "Codings")
                if not r.is_dir}
        per_key = key_paths(paths, keys)
        rels = project_paths(paths) + [p for k in keys for p in per_key[k]]
        copied = self._sync_files(ws, rels, state["files"], made)
        prefilled = self._prefill(ws, entry, keys, have, made, state)
        # forget the copies of papers that gave way (the prefill baselines stay: the
        # author's files come back untouched if the paper does)
        gone = set(removed)
        for rel in list(state["files"]):
            if protocol.classify(rel).key in gone:
                state["files"].pop(rel, None)
        self._write_state(ws, state)
        return {**copied, "prefilled": prefilled, "restored": restored, "moved": moved}

    def _invitation(self, entry: dict, ws: WebDAV | None = None) -> dict:
        ws = ws or self._ws(entry)
        link = _parse_json(ws.get(LINK_FILE), {}) or {}
        public_root = str(link.get("public_root") or "")
        password = self._password(public_root) if public_root else None
        if not password:
            raise sharelink.ShareLinkError(
                "no_password",
                "The link password of this workspace is not stored on this computer, so the "
                "invitation cannot be generated again.")
        member = self._author_row(entry, ws)
        project = ""
        try:
            project = str(self.client.project(self.pid).get("name") or "")
        except Exception:                                    # noqa: BLE001 - a name is cosmetic
            project = ""
        label = f"{project} (author: {entry['name']})" if project else f"Author: {entry['name']}"
        text = invite_mod.build_invite(
            root=public_root, project=label,
            member={"username": member.get("username"), "display_name": member.get("display_name"),
                    "invite_id": member.get("invite_id"), "tags": member.get("tags") or []},
            password=password)
        return {"invitation": text,
                "filename": invite_mod.invitation_filename(label, entry["name"]),
                "url": sharelink.share_url_for(public_root),
                "instructions": invite_mod.instructions(label, entry["name"], public_root),
                "member": {k: member.get(k) for k in ("username", "display_name", "tags", "tasks",
                                                      "invite_id", "revoked", "invited_at")}}

    def invitation(self, aid: str) -> dict:
        entry = self._entry(aid)
        if entry.get("status") == STATUS_WITHDRAWN:
            raise BadRequestError("This author's invitation was withdrawn.", 400, "bad_request")
        out = self._invitation(entry)
        out["author"] = entry
        return out

    def fetch(self, aid: str) -> dict:
        """Copy the author's own tag files into the main project (idempotent).

        Only owned files of the author's tag for the workspace's papers are taken
        (whatever else the folder holds); they land at the same paths in the
        project's working copy, so the normal sync pushes them and the Agreement
        tab compares them with the canonical coding.
        """
        entry = self._entry(aid)
        ws = self._ws(entry)
        mirror = self._mirror()
        keys, tag = set(entry.get("keys") or ()), entry["tag"]
        prefilled = self._read_state(ws)["prefilled"]
        changed: list[str] = []
        unchanged: list[str] = []
        untouched: list[str] = []
        skipped: list[dict] = []
        for prop in self._list_names(ws, "Codings"):
            if prop.is_dir:
                continue
            rel = prop.path
            fc = protocol.classify(rel)
            if fc.kind != "owned" or fc.tag != tag or fc.stage != "coding":
                continue                                    # not the author's: never touched
            if fc.key not in keys:
                skipped.append({"path": rel, "reason": "not one of the author's papers"})
                continue
            if not rel.endswith((".json", ".md")):
                skipped.append({"path": rel, "reason": "not a coding file"})
                continue
            data = ws.get(rel)
            if prefilled.get(rel) == hashlib.sha256(data).hexdigest():
                untouched.append(rel)                       # still the settled coding: no suggestion
                continue
            if rel.endswith(".json"):
                try:
                    json.loads(data.decode("utf-8"))
                except (ValueError, UnicodeDecodeError):
                    skipped.append({"path": rel, "reason": "not valid JSON"})
                    continue
            if self._read_main(rel) == data:
                unchanged.append(rel)
                continue
            atomic_write_bytes(mirror.abspath(rel), data, fsync=False)
            changed.append(rel)
        if changed:
            try:
                self.store.kick()
            except Exception:                                # noqa: BLE001 - the next tick pushes
                pass
        self._save(aid, last_fetch=self._now())
        return {"changed": len(changed), "unchanged": len(unchanged), "untouched": len(untouched),
                "skipped": skipped, "files": changed}

    def _read_main(self, rel: str) -> bytes | None:
        full = self._mirror().abspath(rel)
        if os.path.isfile(full):
            with open(full, "rb") as fh:
                return fh.read()
        try:
            return self.client.dav.get(rel)
        except NotFoundError:
            return None

    def update(self, aid: str, keys=None) -> dict:
        """Refresh the workspace from the project; add / remove papers when *keys* says so."""
        self.client._require_admin("update an author workspace")
        entry = self._entry(aid)
        old = list(entry.get("keys") or ())
        new = self._check_keys(keys) if keys is not None else old
        removed = [k for k in old if k not in new]
        ws = self._ws(entry)
        entry = self._save(aid, keys=new)
        try:
            result = self._populate(ws, entry, new, removed)
        except Exception as exc:
            self._save(aid, status=STATUS_INCOMPLETE, error=str(exc)[:300])
            raise
        status = STATUS_WITHDRAWN if entry.get("status") == STATUS_WITHDRAWN else STATUS_ACTIVE
        entry = self._save(aid, status=status, error=None, last_update=self._now())
        return {**result, "added": [k for k in new if k not in old], "removed": removed,
                "author": entry}

    def withdraw(self, aid: str) -> dict:
        """Delete the share link, mark the workspace withdrawn (the folder stays)."""
        self.client._require_admin("withdraw an author")
        entry = self._entry(aid)
        ws = self._ws(entry)
        link = {}
        try:
            link = _parse_json(ws.get(LINK_FILE), {}) or {}
        except NotFoundError:
            pass
        share_id = str(entry.get("share_id") or link.get("share_id") or "")
        if share_id:
            ocs = self.ocs_factory()
            try:
                ocs.delete_share(share_id)
            finally:
                ocs.close()
        if link.get("public_root"):
            sharelink.forget_link_password(link["public_root"], self.fallback_dir,
                                           use_keyring=self.store.use_keyring)
        try:
            rows = self._read_members(ws)
            for row in rows:
                if row.get("role") == protocol.AUTHOR_ROLE:
                    row["revoked"] = True
            self._write_members(ws, rows)
        except NotFoundError:
            pass
        entry = self._save(aid, status=STATUS_WITHDRAWN, withdrawn=self._now())
        return {"author": entry}


__all__ = ["AuthorShares", "REMOVED_DIR", "STATUS_ACTIVE", "STATUS_WITHDRAWN", "WORKSPACE_SUFFIX",
           "files_dav", "files_location", "key_paths", "project_paths", "workspace_dav",
           "workspace_folder"]
