"""Author workspaces (owner decision 2026-12-19): authors of included papers see
exactly their own papers, in a SEPARATE Nextcloud folder with its own share link.

The owner is signed in with his Nextcloud account (the project is the folder
``Proj`` of his files).  He invites an author for two of three papers: a sibling
folder ``Proj - authors/<name>-<id>`` outside the project folder gets the
papers' files, the author's prefilled coding and its own public share link.  The
author's app joins with the invitation and can reach nothing else - whatever it
does.  The owner then fetches the author's suggestions into the project, updates
the workspace (add / remove papers) and finally withdraws it.
"""

from __future__ import annotations

import json
import os

import pytest

import app as app_module
import routes_online
import studio_state
from online import invite as invite_mod
from online import keyring_store
from online.store import OnlineStore
from online.tests.webdav_fake import WebDAVFake
from studio_state import S

OWNER_PW = "own-app-password"
EXTRACTION = {
    "K1": [{"Study_ID": "K1_Exp1", "Title": "Paper one", "N_Analyzed": 100}],
    "K2": [{"Study_ID": "K2_Exp1", "Title": "Paper two", "N_Analyzed": 200}],
    "K3": [{"Study_ID": "K3_Exp1", "Title": "Paper three", "N_Analyzed": 300}],
}

PROJECT_FILES = {
    "Project/project.json": b'{"scheme": "x"}\n',
    "Project/scheme.json": b'{"fields": []}\n',
    "Project/criteria.json": b"{}\n",
    # the owner's compile inputs: they carry other papers' records, never copied
    "Project/master_base.xlsx": b"PK-master-base",
    "Project/master_records.csv.gz": b"records-of-all-papers",
}


def _extraction(key: str) -> bytes:
    return (json.dumps(EXTRACTION[key], indent=1) + "\n").encode()


def _project_files() -> dict[str, bytes]:
    files = dict(PROJECT_FILES)
    for k in EXTRACTION:
        files.update({
            f"Papers/{k}.pdf": f"%PDF {k}".encode(),
            f"Text/{k}.txt": f"text of {k}\n".encode(),
            f"Supplements/{k} Supplement 1.pdf": f"%PDF supp {k}".encode(),
            f"Extraction/{k}.json": _extraction(k),
            f"Extraction/{k}.md": f"notes {k}\n".encode(),
            f"Datasets/{k}/{k} - harmonized.csv": b"id,dv_a\n1,0.5\n",
            f"Datasets/{k}/{k} - harmonized_variables.csv": b"name,role\ndv_a,dv\n",
            f"Datasets/{k}/{k} - variables.csv": b"a,b\n",
            f"Datasets/{k}/harmonizer.py": b"print('harmonize')\n",
            f"Datasets/{k}/raw_data.sav": b"RAW-DATA",                       # immutable: never copied
            f"Datasets/{k}/{k} - harmonized - SB.csv": b"id\n1\n",             # AI-route twin: never copied
            f"Codings/{k} - SB.json": b'{"route": "SB"}\n',                    # another coder's coding
            f"Codings/{k} - Zed.json": b'{"coder": "Zed"}\n',
            f"Reproduction/{k}.md": b"repro\n",
        })
    return files


class FakeKeyring:
    def __init__(self):
        self.store: dict = {}

    def set_password(self, service, account, secret):
        self.store[(service, account)] = secret

    def get_password(self, service, account):
        return self.store.get((service, account))

    def delete_password(self, service, account):
        self.store.pop((service, account), None)


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    original = S.ROOT
    monkeypatch.setenv("CODINGSTUDIO_CONFIG", str(tmp_path / "config.json"))
    monkeypatch.setenv("CODINGSTUDIO_ONLINE_DIR", str(tmp_path / "online"))
    routes_online.set_store(None)
    routes_online._ACTIVE.clear()
    routes_online._REOPEN.update(running=False, failed=None)
    S.online = False
    S.store = None
    yield
    try:
        if routes_online._STORE is not None:
            routes_online._STORE.close()
    except Exception:                           # noqa: BLE001
        pass
    S.online = False
    S.store = None
    routes_online.set_store(None)
    routes_online._ACTIVE.clear()
    routes_online._REOPEN.update(running=False, failed=None)
    if original and os.path.isdir(original):
        S.configure(original)


@pytest.fixture
def keyring(monkeypatch):
    kr = FakeKeyring()
    monkeypatch.setattr(keyring_store, "_keyring", kr)
    return kr


@pytest.fixture
def client():
    app_module.app.config["TESTING"] = True
    return app_module.app.test_client()


@pytest.fixture
def share(tmp_path):
    """The owner's Nextcloud files: ``Proj/`` is the project (three papers)."""
    root = tmp_path / "files"
    proj = root / "Proj"
    for rel, data in _project_files().items():
        path = proj / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    (proj / ".studio").mkdir()
    (proj / ".studio" / "members.json").write_text(json.dumps({"members": [
        {"username": "own", "display_name": "Owner", "role": "owner", "tags": ["O"], "tasks": []}]}),
        encoding="utf-8")
    fake = WebDAVFake(str(root))
    fake.state.users = {"own": OWNER_PW}
    url = fake.start()
    try:
        yield fake, url, tmp_path
    finally:
        fake.stop()


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def _owner(client, url):
    r = client.post("/api/online/connect", json={
        "kind": "nextcloud", "url": url, "username": "own",
        "app_password": OWNER_PW, "folder": "Proj"})
    assert r.status_code == 200, r.get_json()
    pid = r.get_json()["projects"][0]["id"]
    r = client.post("/api/online/open", json={"project_id": pid})
    assert r.status_code == 200, r.get_json()
    store = routes_online._STORE
    store.sync_now()
    return store


def _create(client, name="Fiona Fox", keys=("K1", "K2")):
    r = client.post("/api/online/admin/authors", json={"name": name, "keys": list(keys)})
    assert r.status_code == 200, r.get_json()
    return r.get_json()


def _join(base, text):
    inv = invite_mod.parse_invite(text)
    store = OnlineStore(base_dir=str(base), debounce=0, autostart=False, use_keyring=False)
    store.connect_nextcloud(inv["root"], inv["member"]["username"], inv["password"], folder="",
                            webdav_root=inv["root"], auth_user="anonymous", login="link",
                            invite_id=inv["member"].get("invite_id"))
    store.open(store.client.project_id, start=False)
    return store


def _tree(folder) -> set[str]:
    out = set()
    for dirpath, _dirs, files in os.walk(folder):
        for f in files:
            out.add(os.path.relpath(os.path.join(dirpath, f), folder).replace("\\", "/"))
    return out


def _read(folder, rel):
    path = os.path.join(folder, *rel.split("/"))
    return open(path, "rb").read() if os.path.exists(path) else None


def _write_local(store, rel, data: bytes):
    full = os.path.join(store.root, *rel.split("/"))
    os.makedirs(os.path.dirname(full), exist_ok=True)
    with open(full, "wb") as fh:
        fh.write(data)


# ---------------------------------------------------------------------------
# 1. the workspace, the invitation, the confinement
# ---------------------------------------------------------------------------

def test_the_workspace_is_a_sibling_folder_with_only_the_chosen_papers(client, share, keyring):
    fake, url, tmp = share
    _owner(client, url)
    papers = client.get("/api/online/admin/authors/papers").get_json()["papers"]
    assert papers == ["K1", "K2", "K3"]

    made = _create(client)
    entry = made["author"]
    assert entry["status"] == "active" and entry["keys"] == ["K1", "K2"]
    ws_rel = entry["workspace"]
    # outside the project folder: a sibling whose parent is "<project> - authors"
    assert ws_rel.startswith("Proj - authors/") and not ws_rel.startswith("Proj/")
    ws = os.path.join(fake.root, *ws_rel.split("/"))
    assert os.path.isdir(ws)
    assert not any(p.startswith("Proj - authors") for p in _tree(os.path.join(fake.root, "Proj")))

    files = _tree(ws)
    for k in ("K1", "K2"):
        for rel in (f"Papers/{k}.pdf", f"Text/{k}.txt", f"Supplements/{k} Supplement 1.pdf",
                    f"Extraction/{k}.json", f"Extraction/{k}.md",
                    f"Datasets/{k}/{k} - harmonized.csv",
                    f"Datasets/{k}/{k} - harmonized_variables.csv",
                    f"Datasets/{k}/{k} - variables.csv", f"Datasets/{k}/harmonizer.py"):
            assert rel in files, rel
    # nothing of K3, no raw data, no AI twin, no foreign coding, no reproduction, no compile inputs
    assert not [f for f in files if "K3" in f]
    assert not [f for f in files if "raw_data" in f or " - SB" in f or "Zed" in f]
    assert not [f for f in files if f.startswith("Reproduction/")]
    assert "Project/project.json" in files and "Project/scheme.json" in files
    assert "Project/master_base.xlsx" not in files and "Project/master_records.csv.gz" not in files

    # the author's prefilled coding is the settled coding
    tag = entry["tag"]
    assert tag and tag not in ("SB", "MM", "DS", "O")
    for k in ("K1", "K2"):
        assert _read(ws, f"Codings/{k} - {tag}.json") == _extraction(k)
        assert _read(ws, f"Codings/{k} - {tag}.json") == _read(ws, f"Extraction/{k}.json")
        assert _read(ws, f"Codings/{k} - {tag}.md") == f"notes {k}\n".encode()

    # its own share link, a normal invitation, the password only in the owner's keyring
    link = json.loads(_read(ws, ".studio/link.json"))
    assert fake.state.shares[link["token"]]["path"] == "/" + ws_rel
    assert entry["share_id"] == link["share_id"]
    inv = invite_mod.parse_invite(made["invitation"])
    assert inv["root"] == link["public_root"] and inv["member"]["tags"] == [tag]
    assert inv["password"] and inv["password"] == fake.state.shares[link["token"]]["password"]
    members = json.loads(_read(ws, ".studio/members.json"))["members"]
    author = next(m for m in members if m["role"] == "author")
    assert author["tags"] == [tag] and author["tasks"] == ["coding", "harmonize"]
    assert author["login"] == "link" and not author["revoked"]
    assert any(m["role"] == "owner" and m["username"] == "own" for m in members)

    # the registry in the project: no password, no token
    registry_bytes = _read(os.path.join(fake.root, "Proj"), "Project/authors.json")
    registry = json.loads(registry_bytes)["authors"]
    assert [r["id"] for r in registry] == [entry["id"]]
    assert registry[0]["keys"] == ["K1", "K2"] and registry[0]["workspace"] == ws_rel
    assert inv["password"].encode() not in registry_bytes and link["token"].encode() not in registry_bytes

    # the invitation can be shown again, unchanged
    again = client.get(f"/api/online/admin/authors/{entry['id']}/invitation").get_json()
    assert invite_mod.parse_invite(again["invitation"])["member"] == inv["member"]


def test_the_author_sees_only_their_papers_and_writes_only_their_own_tag_files(client, share, keyring):
    fake, url, tmp = share
    _owner(client, url)
    made = _create(client)
    tag, ws = made["author"]["tag"], os.path.join(fake.root, *made["author"]["workspace"].split("/"))
    me = _join(tmp / "author", made["invitation"])
    try:
        me.sync_now()
        who = me.me()
        assert who["role"] == "author" and who["tags"] == [tag] and who.get("login") == "link"
        assert me.list_keys() == {"K1", "K2"}
        local = _tree(me.root)
        assert not [f for f in local if "K3" in f or "_removed" in f]
        assert f"Codings/K1 - {tag}.json" in local
        # no analysis, whatever the tasks
        right = studio_state.analysis_right_for(who)
        assert right["allowed"] is False and right["source"] == "author" and "author workspace" in right["reason"]
        wide = {**who, "tasks": ["abstract", "fulltext", "coding", "settle", "harmonize", "reproduce", "analysis"]}
        assert studio_state.may_run_analysis_for(wide) is False

        edited = json.dumps([{"Study_ID": "K1_Exp1", "Title": "Paper one", "N_Analyzed": 101}]).encode()
        _write_local(me, f"Codings/K1 - {tag}.json", edited)                          # their own file
        _write_local(me, f"Codings/K1 - harmonizer - {tag}.json", b'{"overrides": {}}')   # their draft
        _write_local(me, "Extraction/K1.json", b'{"tampered": 1}')                     # shared: refused
        _write_local(me, "Datasets/K1/K1 - harmonized_variables.csv", b"x\n")         # shared: refused
        _write_local(me, "Codings/K1 - Zed.json", b'{"coder": "me"}')                 # somebody else's tag
        _write_local(me, "Project/authors.json", b"{}")                               # admin: refused
        me.sync_now()

        assert _read(ws, f"Codings/K1 - {tag}.json") == edited
        assert _read(ws, f"Codings/K1 - harmonizer - {tag}.json") == b'{"overrides": {}}'
        assert _read(ws, "Extraction/K1.json") == _extraction("K1")
        assert _read(ws, "Datasets/K1/K1 - harmonized_variables.csv") == b"name,role\ndv_a,dv\n"
        assert _read(ws, "Codings/K1 - Zed.json") is None
        assert _read(ws, "Project/authors.json") is None
        # the project folder is out of reach of the workspace link, whatever it asks for
        assert _read(os.path.join(fake.root, "Proj"), "Codings/K1 - Zed.json") == b'{"coder": "Zed"}\n'
    finally:
        me.close()


# ---------------------------------------------------------------------------
# 2. fetch, update, withdraw
# ---------------------------------------------------------------------------

def test_fetch_update_and_withdraw(client, share, keyring):
    fake, url, tmp = share
    owner = _owner(client, url)
    made = _create(client)
    aid, tag = made["author"]["id"], made["author"]["tag"]
    ws = os.path.join(fake.root, *made["author"]["workspace"].split("/"))
    proj = os.path.join(fake.root, "Proj")
    me = _join(tmp / "author", made["invitation"])
    try:
        me.sync_now()
        # nothing suggested yet: the untouched prefill is not a suggestion
        r = client.post(f"/api/online/admin/authors/{aid}/fetch").get_json()
        assert r["changed"] == 0 and r["untouched"] == 4

        edited = json.dumps([{"Study_ID": "K1_Exp1", "Title": "Paper one", "N_Analyzed": 101}]).encode()
        _write_local(me, f"Codings/K1 - {tag}.json", edited)
        _write_local(me, f"Codings/K1 - harmonizer - {tag}.json", b'{"overrides": {}}')
        me.sync_now()

        # a stray file a hand-made WebDAV client could have left: never fetched
        with open(os.path.join(ws, "Codings", "K1 - Zed.json"), "wb") as fh:
            fh.write(b'{"coder": "intruder"}')
        with open(os.path.join(ws, "Codings", f"K3 - {tag}.json"), "wb") as fh:
            fh.write(b"{}")

        r = client.post(f"/api/online/admin/authors/{aid}/fetch").get_json()
        assert r["changed"] == 2 and sorted(r["files"]) == sorted(
            [f"Codings/K1 - {tag}.json", f"Codings/K1 - harmonizer - {tag}.json"])
        assert [s["path"] for s in r["skipped"]] == [f"Codings/K3 - {tag}.json"]
        owner.sync_now()
        assert _read(proj, f"Codings/K1 - {tag}.json") == edited          # pushed by the normal sync
        assert _read(proj, f"Codings/K1 - harmonizer - {tag}.json") == b'{"overrides": {}}'
        assert _read(proj, "Codings/K1 - Zed.json") == b'{"coder": "Zed"}\n'
        assert _read(proj, f"Codings/K3 - {tag}.json") is None
        # idempotent
        r = client.post(f"/api/online/admin/authors/{aid}/fetch").get_json()
        assert r["changed"] == 0 and r["unchanged"] == 2

        # the listing says when the author last changed something
        row = client.get("/api/online/admin/authors").get_json()["authors"][0]
        assert row["author_files"] >= 2 and row["last_author_change"] and row["last_fetch"]

        # --- update: the settled coding of K2 changes; K3 is added; K1 is taken away
        os.unlink(os.path.join(ws, "Codings", f"K3 - {tag}.json"))               # the stray file goes
        _write_local(me, f"Codings/K2 - {tag}.json", b'{"mine": "k2"}')       # the author's own K2
        me.sync_now()
        new_k2 = b'[{"Study_ID": "K2_Exp1", "Title": "Paper two", "N_Analyzed": 222}]\n'
        with open(os.path.join(proj, "Extraction", "K2.json"), "wb") as fh:
            fh.write(new_k2)
        owner.sync_now()
        r = client.post(f"/api/online/admin/authors/{aid}/update", json={"keys": ["K2", "K3"]})
        assert r.status_code == 200, r.get_json()
        out = r.get_json()
        assert out["added"] == ["K3"] and out["removed"] == ["K1"]
        assert out["author"]["keys"] == ["K2", "K3"] and out["author"]["status"] == "active"
        files = _tree(ws)
        assert "Papers/K3.pdf" in files and f"Codings/K3 - {tag}.json" in files
        assert _read(ws, f"Codings/K3 - {tag}.json") == _extraction("K3")
        assert _read(ws, "Extraction/K2.json") == new_k2                       # refreshed from the project
        assert _read(ws, f"Codings/K2 - {tag}.json") == b'{"mine": "k2"}'      # the author's own: kept
        # K1 was MOVED, nothing deleted - and its author files with it
        assert not [f for f in files if "K1" in f and not f.startswith("_removed/")]
        assert _read(ws, "_removed/Papers/K1.pdf") == b"%PDF K1"
        assert _read(ws, "_removed/Datasets/K1/K1 - harmonized.csv") == b"id,dv_a\n1,0.5\n"
        assert _read(ws, f"_removed/Codings/K1 - {tag}.json") == edited
        assert not os.path.exists(os.path.join(ws, "Datasets", "K1"))
        # a second update changes nothing
        again = client.post(f"/api/online/admin/authors/{aid}/update", json={}).get_json()
        assert again["copied"] == 0 and again["prefilled"] == 0 and again["moved"] == 0

        # the author's app: K1 is gone, K3 is there, the parked papers are not mirrored
        me.sync_now()
        assert me.list_keys() == {"K2", "K3"}
        assert not [f for f in _tree(me.root) if f.startswith("_removed")]

        # a paper that comes back gets the author's earlier files back
        r = client.post(f"/api/online/admin/authors/{aid}/update", json={"keys": ["K1", "K2", "K3"]})
        assert r.status_code == 200, r.get_json()
        assert _read(ws, f"Codings/K1 - {tag}.json") == edited
        assert _read(ws, "Papers/K1.pdf") == b"%PDF K1"
        assert _read(ws, f"_removed/Codings/K1 - {tag}.json") is None

        # an unknown paper is refused
        r = client.post(f"/api/online/admin/authors/{aid}/update", json={"keys": ["Nope"]})
        assert r.status_code == 400

        # --- withdraw: the share is gone, the folder stays, the row is revoked
        token = json.loads(_read(ws, ".studio/link.json"))["token"]
        assert token in fake.state.shares
        r = client.delete(f"/api/online/admin/authors/{aid}")
        assert r.status_code == 200 and r.get_json()["author"]["status"] == "withdrawn"
        assert token not in fake.state.shares
        assert os.path.isdir(ws) and _read(ws, "Papers/K2.pdf")
        members = json.loads(_read(ws, ".studio/members.json"))["members"]
        assert next(m for m in members if m["role"] == "author")["revoked"] is True
        link_login = me.client.link_health(max_age=0)
        assert link_login["ok"] is False
        assert client.get(f"/api/online/admin/authors/{aid}/invitation").status_code == 400
        # the owner can still fetch from a withdrawn workspace
        assert client.post(f"/api/online/admin/authors/{aid}/fetch").status_code == 200
        row = client.get("/api/online/admin/authors").get_json()["authors"][0]
        assert row["status"] == "withdrawn"
    finally:
        me.close()


def test_two_authors_get_separate_workspaces_and_distinct_tags(client, share, keyring):
    fake, url, tmp = share
    _owner(client, url)
    a = _create(client, "Fiona Fox", ["K1"])
    b = _create(client, "Franz Fuchs", ["K2", "K3"])
    assert a["author"]["tag"] != b["author"]["tag"]
    # "OG" is the reserved name of the original coding: never an author's tag
    assert _create(client, "Olga Gruen", ["K3"])["author"]["tag"] != "OG"
    assert a["author"]["workspace"] != b["author"]["workspace"]
    ws_a = os.path.join(fake.root, *a["author"]["workspace"].split("/"))
    ws_b = os.path.join(fake.root, *b["author"]["workspace"].split("/"))
    assert not [f for f in _tree(ws_a) if "K2" in f or "K3" in f]
    assert not [f for f in _tree(ws_b) if "K1" in f]
    ra, rb = (invite_mod.parse_invite(x["invitation"])["root"] for x in (a, b))
    assert ra != rb
    rows = client.get("/api/online/admin/authors").get_json()["authors"]
    assert [r["keys"] for r in rows] == [["K1"], ["K2", "K3"], ["K3"]]
    # a missing paper or name is a clear 400
    assert client.post("/api/online/admin/authors", json={"name": "", "keys": ["K1"]}).status_code == 400
    assert client.post("/api/online/admin/authors", json={"name": "X", "keys": []}).status_code == 400
    assert client.post("/api/online/admin/authors", json={"name": "X", "keys": ["Nope"]}).status_code == 400


def test_a_project_without_a_folder_or_ocs_gets_a_clear_answer(client, share, keyring):
    fake, url, tmp = share
    fake.state.ocs = False
    _owner(client, url)
    r = client.post("/api/online/admin/authors", json={"name": "Fiona Fox", "keys": ["K1"]})
    assert r.status_code == 400 and r.get_json()["error"] == "ocs_unavailable"
    # nothing was left behind: no workspace folder, no registry entry
    parent = os.path.join(fake.root, "Proj - authors")
    assert not os.path.isdir(parent) or not os.listdir(parent)
    assert client.get("/api/online/admin/authors").get_json()["authors"] == []


def test_a_project_that_is_not_a_folder_of_the_owners_files_is_refused_clearly(client, share, keyring):
    fake, url, tmp = share
    # the project is the whole share (a plain WebDAV root): no sibling folder can exist
    r = client.post("/api/online/connect", json={
        "kind": "nextcloud", "url": url, "username": "own", "app_password": OWNER_PW,
        "folder": "", "webdav_root": url + "/remote.php/dav/files/own/Proj/"})
    assert r.status_code == 200, r.get_json()
    pid = r.get_json()["projects"][0]["id"]
    assert client.post("/api/online/open", json={"project_id": pid}).status_code == 200
    routes_online._STORE.sync_now()
    r = client.post("/api/online/admin/authors", json={"name": "Fiona Fox", "keys": ["K1"]})
    assert r.status_code == 200      # the account URL names the folder: it works

    routes_online._STORE.close()
    routes_online.set_store(None)
    r = client.post("/api/online/connect", json={
        "kind": "nextcloud", "url": url, "username": "own", "app_password": OWNER_PW,
        "folder": "", "webdav_root": url})
    assert r.status_code == 200, r.get_json()
    pid = r.get_json()["projects"][0]["id"]
    assert client.post("/api/online/open", json={"project_id": pid}).status_code == 200
    r = client.post("/api/online/admin/authors", json={"name": "Anna", "keys": ["K1"]})
    assert r.status_code == 400 and "folder inside your own Nextcloud files" in r.get_json()["message"]
