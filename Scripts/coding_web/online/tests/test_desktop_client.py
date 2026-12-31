"""A project the Nextcloud desktop client already syncs is not copied again.

Owner report 2026-12-30: opening a project as a Nextcloud project kept a second
5 GB copy beside the folder the desktop client had in sync all along.

* ``online/desktop_client.py`` finds that folder in the client's config;
* ``/api/online/open``, ``/api/online/reopen`` and the start-up reopen answer
  ``already_synced`` before anything is downloaded; ``own_copy`` opens the
  separate copy and is remembered.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess

import pytest

import app as app_module
import routes_online
from online import desktop_client
from online.store import unsent_count
from online.tests.test_saved_connections import (  # noqa: F401 - fixtures
    APP_PASSWORD, MEMBERS, _isolate, _restart, client, keyring)
from online.tests.webdav_fake import WebDAVFake
from studio_state import S, load_config

URL = "https://cloud.example.org"
FOLDER = "Studium/meta"


def _cfg(tmp_path, monkeypatch, rows, url=URL, user="a", extra=""):
    """A synthetic nextcloud.cfg; *rows* are ``(localPath, targetPath, paused)``."""
    lines = ["[General]", "clientVersion=4.0.0", "0\\url=https://not-an-account.example.org", "",
             "[Accounts]", "version=13", f"0\\url={url}", f"0\\dav_user={user}",
             "0\\http_user=other", "0\\authType=webflow"]
    for i, (local, target, paused) in enumerate(rows, 1):
        kind = ("Folders", "FoldersWithPlaceholders", "Multifolders")[i % 3]
        lines += [f"0\\{kind}\\{i}\\localPath={local}", f"0\\{kind}\\{i}\\targetPath={target}",
                  f"0\\{kind}\\{i}\\paused={'true' if paused else 'false'}"]
    path = tmp_path / "nextcloud.cfg"
    path.write_text("\n".join(lines) + "\n" + extra, encoding="utf-8")
    monkeypatch.setenv("CODINGSTUDIO_NC_CLIENT_CFG", str(path))
    return path


def _project(folder, marker="Project/project.json"):
    target = folder / marker
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("{}", encoding="utf-8")
    return folder


def _posix(path):
    return str(path).replace("\\", "/") + "/"


def _same(a, b):
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(str(b)))


# ---------------------------------------------------------------------------
# the client's config
# ---------------------------------------------------------------------------

def test_a_parent_target_path_matches(tmp_path, monkeypatch):
    want = _project(tmp_path / "nc" / "Studium" / "meta")
    _cfg(tmp_path, monkeypatch, [(_posix(tmp_path / "nc"), "/", False)])
    found = desktop_client.synced_folder(URL, "a", FOLDER)
    assert _same(found["path"], want) and found["paused"] is False
    # the scheme, a default port, the case of host and user, extra slashes
    assert desktop_client.synced_folder("http://Cloud.Example.org:443/", "A", "/Studium//meta/") == found


def test_the_same_target_path_and_the_longest_match(tmp_path, monkeypatch):
    _project(tmp_path / "nc" / "Studium" / "meta")
    own = _project(tmp_path / "elsewhere", "Extraction/K1.json")       # an Extraction folder is enough
    _cfg(tmp_path, monkeypatch, [(_posix(tmp_path / "nc"), "/", False),
                                 (_posix(own), "/Studium/meta", True)])
    found = desktop_client.synced_folder(URL, "a", FOLDER)
    assert _same(found["path"], own) and found["paused"] is True


@pytest.mark.parametrize("url, user", [
    ("https://other.example.org", "a"), (URL + ":8443", "a"), (URL + "/nextcloud", "a"),
    (URL, "b"), (URL, "other"), (URL, ""), ("", "a")])
def test_another_server_or_user_does_not_match(tmp_path, monkeypatch, url, user):
    _project(tmp_path / "nc" / "Studium" / "meta")
    _cfg(tmp_path, monkeypatch, [(_posix(tmp_path / "nc"), "/", False)])
    assert desktop_client.synced_folder(url, user, FOLDER) is None


def test_the_login_name_and_a_base_path_match(tmp_path, monkeypatch):
    _project(tmp_path / "nc" / "Studium" / "meta")
    _cfg(tmp_path, monkeypatch, [(_posix(tmp_path / "nc"), "/", False)], url=URL + "/cloud",
         user="uid-77", extra="0\\webflow_user=anna@example.org\n")
    assert desktop_client.synced_folder(URL + "/cloud/", "Anna@example.org", FOLDER)


def test_a_target_path_matches_whole_segments_only(tmp_path, monkeypatch):
    _project(tmp_path / "nc" / "x")
    _project(tmp_path / "nc" / "2" / "x")
    _cfg(tmp_path, monkeypatch, [(_posix(tmp_path / "nc"), "/Studium", False)])
    assert desktop_client.synced_folder(URL, "a", "Studium2/x") is None
    assert desktop_client.synced_folder(URL, "a", "Studium/x")
    assert desktop_client.synced_folder(URL, "a", "Studium/../x") is None


@pytest.mark.parametrize("written", [
    "Universität",                      # UTF-8 as it is
    "Universit\\xe4t",                  # Qt: \xNN, the next character is no hex digit
    '"Universit\\xe4""t"',              # ended by a closed and reopened quote
])
def test_umlaut_paths(tmp_path, monkeypatch, written):
    want = _project(tmp_path / "Universität" / "Prüfung")
    base = _posix(tmp_path)
    local = f'"{base}{written[1:]}' if written.startswith('"') else base + written
    _cfg(tmp_path, monkeypatch, [(local, "/", False)])
    found = desktop_client.synced_folder(URL, "a", "Pru\u0308fung")     # decomposed on the server
    assert found and _same(found["path"], want)


def test_qt_values():
    assert desktop_client._value('"a, b; c"') == "a, b; c"
    assert desktop_client._value("C:\\\\x41") == "C:\\x41"               # an escaped backslash
    assert desktop_client._value("\\xe4\\x62") == "äb"                   # Qt escapes the next hex digit too
    assert desktop_client._value("\\xd83d\\xde00") == "\U0001F600"
    assert "ä" not in desktop_client._value("\\xe4b")                    # greedy, like Qt


def test_a_missing_folder_or_one_that_is_no_project(tmp_path, monkeypatch):
    _cfg(tmp_path, monkeypatch, [(_posix(tmp_path / "nc"), "/", False)])
    assert desktop_client.synced_folder(URL, "a", FOLDER) is None
    (tmp_path / "nc" / "Studium" / "meta" / "Papers").mkdir(parents=True)
    assert desktop_client.synced_folder(URL, "a", FOLDER) is None


def test_no_client_and_an_unreadable_config(tmp_path, monkeypatch):
    for value in ("none", str(tmp_path / "missing.cfg"), str(tmp_path)):
        monkeypatch.setenv("CODINGSTUDIO_NC_CLIENT_CFG", value)
        assert desktop_client.synced_folder(URL, "a", FOLDER) is None
    bad = tmp_path / "bad.cfg"
    bad.write_bytes(b"\xff\xfe[Accounts]\n[Accounts]\n0\\url\n0\\url=http://[\n0\\dav_user=a\n=\n")
    monkeypatch.setenv("CODINGSTUDIO_NC_CLIENT_CFG", str(bad))
    assert desktop_client.synced_folder(URL, "a", FOLDER) is None


def test_only_an_account_root_has_a_folder():
    f = desktop_client.account_folder
    assert f(URL + "/nc/remote.php/dav/files/a/Pr%C3%BCf/x") == (URL + "/nc", "Prüf/x")
    assert f(URL + "/remote.php/dav/files/a") == (URL, "")
    for other in (URL + "/public.php/dav/files/tok", "https://syncandshare.lrz.de/webdav/x", URL, ""):
        assert f(other) is None


# ---------------------------------------------------------------------------
# the routes
# ---------------------------------------------------------------------------

@pytest.fixture
def cloud(tmp_path):
    """A Nextcloud whose account holds the project at ``Studium/meta``."""
    root = tmp_path / "server"
    project = _project(root / "Studium" / "meta")
    (project / "Text").mkdir()
    (project / "Text" / "K1.txt").write_text("paper one\n", encoding="utf-8")
    (project / ".studio").mkdir()
    (project / ".studio" / "members.json").write_text(json.dumps(MEMBERS), encoding="utf-8")
    fake = WebDAVFake(str(root))
    fake.start()
    yield fake
    fake.stop()


@pytest.fixture
def synced(tmp_path, monkeypatch, cloud):
    """The desktop client on this computer keeps the account in sync."""
    local = _project(tmp_path / "nc" / "Studium" / "meta")
    (local / "Text").mkdir()
    _cfg(tmp_path, monkeypatch, [(_posix(tmp_path / "nc"), "/", False)], url=cloud.url)
    return local


def _connect(client, cloud):
    r = client.post("/api/online/connect", json={
        "kind": "nextcloud", "url": cloud.url, "username": "a", "app_password": APP_PASSWORD,
        "folder": FOLDER})
    assert r.status_code == 200, r.get_json()
    return r.get_json()["projects"][0]["id"]


def _mirrors():
    base = os.environ["CODINGSTUDIO_ONLINE_DIR"]
    return [os.path.join(d, s) for d, subs, _f in os.walk(base) for s in subs if s.startswith("nc-")
            and os.path.dirname(d) == base]


def _leave_unsent(root, n=2):
    """What a mirror looks like after *n* changes nobody sent and one that was."""
    with open(os.path.join(root, ".studio", "outbox.jsonl"), "w", encoding="utf-8") as fh:
        for i in range(n):
            fh.write(json.dumps({"op": "put", "path": f"Codings/K{i} - A.json", "base_hash": None,
                                 "new_hash": f"h{i}", "ts": 1}) + "\n")
        fh.write('{"op": "sent", "path": "Codings/K0 - A.json", "hash": "h0"}\n')
        fh.write('{"op": "put", "path": "Text/x.txt", "base_hash": null, "new_hash": "hx", "ts": 1}\n')
        fh.write('{"op": "ack", "path": "Text/x.txt", "pushed": "hx", "head": "hx"}\n')


def test_open_asks_first_and_touches_nothing(client, cloud, synced, keyring):  # noqa: F811
    pid = _connect(client, cloud)
    before, root = len(cloud.state.requests), S.ROOT
    r = client.post("/api/online/open", json={"project_id": pid})
    assert r.status_code == 409
    body = r.get_json()
    assert body["error"] == "already_synced" and body["message"]
    assert _same(body["local_root"], synced)
    assert body["paused"] is False and body["unsent"] == 0
    assert body["connection"]["folder"] == FOLDER and APP_PASSWORD not in json.dumps(body)
    assert len(cloud.state.requests) == before          # no request at all
    assert not os.path.exists(os.environ["CODINGSTUDIO_ONLINE_DIR"])
    assert S.online is False and S.ROOT == root
    assert not load_config().get("online_connections")


def test_own_copy_opens_and_is_remembered(client, cloud, synced, keyring):  # noqa: F811
    pid = _connect(client, cloud)
    r = client.post("/api/online/open", json={"project_id": pid, "own_copy": True})
    assert r.status_code == 200, r.get_json()
    conn = r.get_json()["connection"]
    assert conn["own_copy"] is True and S.online is True
    assert load_config()["online_connections"][0]["own_copy"] is True
    # not asked again: the start-up, a saved connection, the connect dialog
    _restart()
    assert routes_online.reopen_last_on_start() is True
    client.post("/api/online/close")
    assert client.post("/api/online/reopen", json={"id": conn["id"]}).status_code == 200
    client.post("/api/online/close")
    pid = _connect(client, cloud)
    r = client.post("/api/online/open", json={"project_id": pid})
    assert r.status_code == 200 and r.get_json()["connection"]["own_copy"] is True


def test_reopen_and_start_up_ask_too(client, cloud, synced, keyring, tmp_path, monkeypatch):  # noqa: F811
    # the copy was made before the desktop client was set up
    cfg = os.environ["CODINGSTUDIO_NC_CLIENT_CFG"]
    monkeypatch.setenv("CODINGSTUDIO_NC_CLIENT_CFG", "none")
    pid = _connect(client, cloud)
    r = client.post("/api/online/open", json={"project_id": pid})
    assert r.status_code == 200 and r.get_json()["connection"]["own_copy"] is False
    conn_id, mirror = r.get_json()["connection"]["id"], S.ROOT
    _restart()
    _leave_unsent(mirror)
    monkeypatch.setenv("CODINGSTUDIO_NC_CLIENT_CFG", cfg)
    before = len(cloud.state.requests)

    r = client.post("/api/online/reopen", json={"id": conn_id})
    assert r.status_code == 409
    assert r.get_json()["error"] == "already_synced" and r.get_json()["unsent"] == 2
    assert routes_online.reopen_last_on_start() is False
    assert len(cloud.state.requests) == before and S.online is False
    failed = client.get("/api/online/status").get_json()["reopen_failed"]
    assert failed["error"] == "already_synced" and failed["connection"]["id"] == conn_id
    assert _same(failed["local_root"], synced)

    # "Open the synced folder": the question is settled, the next start is local
    r = client.post("/api/root", json={"root": failed["local_root"]})
    assert r.status_code == 200, r.get_json()
    assert client.get("/api/online/status").get_json()["reopen_failed"] is None
    assert load_config()["last_project"] == {"kind": "local"}
    assert any(_same(p, synced) for p in load_config()["recent_projects"])
    assert unsent_count(mirror) == 2                    # still there, untouched

    # "Use a separate copy" on the saved connection
    r = client.post("/api/online/reopen", json={"id": conn_id, "own_copy": True})
    assert r.status_code == 200 and r.get_json()["connection"]["own_copy"] is True


def test_a_paused_folder_is_reported(client, cloud, synced, keyring, tmp_path, monkeypatch):  # noqa: F811
    _cfg(tmp_path, monkeypatch, [(_posix(tmp_path / "nc"), "/", True)], url=cloud.url)
    pid = _connect(client, cloud)
    assert client.post("/api/online/open", json={"project_id": pid}).get_json()["paused"] is True


def test_link_server_and_plain_webdav_connections_are_never_asked(cloud, synced, monkeypatch):
    conn = {"kind": "nextcloud", "url": cloud.url, "server": cloud.url, "username": "a",
            "folder": FOLDER, "project_id": "nc-1"}
    assert routes_online._already_synced(conn)
    assert routes_online._already_synced(dict(conn, login="account"))
    monkeypatch.setattr(desktop_client, "synced_folder", lambda *a: pytest.fail("looked it up"))
    for change in ({"login": "link"}, {"kind": "server"}, {"own_copy": True},
                   {"webdav_root": cloud.url}):
        assert routes_online._already_synced(dict(conn, **change)) is None


def test_the_unsent_count_only_reads(tmp_path):
    assert unsent_count(str(tmp_path / "none")) == 0
    assert not (tmp_path / "none").exists()
    studio = tmp_path / "m" / ".studio"
    studio.mkdir(parents=True)
    _leave_unsent(str(tmp_path / "m"))
    (studio / "state.json").write_text('{"done_pending": [{"key": "K1"}]}', encoding="utf-8")
    with open(studio / "outbox.jsonl", "a", encoding="utf-8") as fh:
        fh.write('{"op": "put", "pa')                   # torn: repaired on open, not here
    before = (studio / "outbox.jsonl").read_bytes()
    assert unsent_count(str(tmp_path / "m")) == 3
    assert (studio / "outbox.jsonl").read_bytes() == before
    assert sorted(p.name for p in studio.iterdir()) == ["outbox.jsonl", "state.json"]


# ---------------------------------------------------------------------------
# the page
# ---------------------------------------------------------------------------

NODE = shutil.which("node")
HARNESS = r"""
const [answers, first, opts] = JSON.parse(process.argv[1]);
const log = [];
const S = { switching: false, active: !!opts.active };
const toast = (title) => log.push(["toast", title]);
const d = { close: () => log.push(["dialog closed"]) };
const line = {};
const $ = (id) => (id === "#online-connect-dialog" ? d : line);
const refreshStatus = async () => {}, releaseAll = () => {};
const promptReconnect = (f) => log.push(["reconnect", f.error]);
const askBeforeLeaving = async () => { log.push(["leaving"]); return { discard: false }; };
const askDiscardForeign = async () => { log.push(["foreign"]); return true; };
const POST = async (path, body) => {
  log.push([path, body]);
  if (opts.fail === path) throw Object.assign(new Error("no"), { status: 400, data: null });
  if (path === "api/root") return { root: body.root };
  if (path === "api/online/close") return { root: "/before" };
  const refuse = (code, data) => { throw Object.assign(new Error(code), { status: 409, code, data }); };
  if (!body.own_copy) refuse("already_synced", first);
  if (opts.foreign && !body.discard_foreign) refuse("foreign_changes", {});
  return { root: "/mirror" };
};
const window = { CS: {
  confirmDialog: async (title, text, ok, danger, alt) => {
    log.push(["ask", title, text, ok, alt]); return answers.shift(); },
  app: { mayLeaveProject: async () => !opts.stay,
         applyRootSwitch: async (r) => { log.push(["switch", r.root]); } } } };
//CODE//
(async () => {
  if (opts.how === "open") await openProject("p1", "Meta");
  else if (opts.how === "start") await settleSynced(first);
  else await reopenSaved("c1", "Meta");
  console.log(JSON.stringify({ log, switching: S.switching, line: line.textContent || "" }));
})();
"""


def _page(answer, how, unsent=0, paused=False, **opts):
    js = open(os.path.join(os.path.dirname(app_module.__file__), "static", "online.js"),
              encoding="utf-8").read()
    code = (js[js.index("  async function askAlreadySynced("):js.index("  function promptReconnect(")]
            + js[js.index("  async function openProject("):js.index("  async function logout(")])
    first = {"local_root": "C:/nc/meta", "unsent": unsent, "paused": paused, "connection": {"id": "c1"}}
    out = subprocess.run([NODE, "-e", HARNESS.replace("//CODE//", code),
                          json.dumps([[answer], first, dict(opts, how=how)])],
                         capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert out.returncode == 0, out.stderr
    data = json.loads(out.stdout)
    assert data["switching"] is False
    ask = next(e for e in data["log"] if e[0] == "ask")
    return data, ask, [e for e in data["log"] if e[0] != "ask"]


needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")


@needs_node
@pytest.mark.parametrize("how", ["open", "reopen", "start"])
def test_the_page_opens_the_folder_the_copy_or_nothing(how):
    path = "api/online/open" if how == "open" else "api/online/reopen"
    ident = {"project_id": "p1"} if how == "open" else {"id": "c1"}
    _data, ask, steps = _page(True, how)
    assert ask[1] == "This project is already on this computer" and "C:/nc/meta" in ask[2]
    assert "paused" not in ask[2] and "not sent" not in ask[2]
    assert ask[3:] == ["Open the synced folder", "Use a separate copy"]
    assert ["api/root", {"root": "C:/nc/meta"}] in steps and ["switch", "C:/nc/meta"] in steps
    assert not any(e[-1].get("own_copy") for e in steps if isinstance(e[-1], dict))

    _data, _ask, steps = _page("alt", how, foreign=True)
    assert [path, dict(ident, own_copy=True, discard_foreign=True)] in steps
    assert ["switch", "/mirror"] in steps and not any(e[0] == "api/root" for e in steps)

    _data, _ask, steps = _page(False, how)
    assert not any(e[0] in ("switch", "api/root", "reconnect") for e in steps)


@needs_node
def test_the_page_says_paused_and_unsent_and_swaps_the_buttons():
    _data, ask, steps = _page(True, "reopen", unsent=3, paused=True)
    assert "paused" in ask[2] and "3 changes" in ask[2]
    assert ask[3:] == ["Use a separate copy", "Open the synced folder"]
    assert ["api/online/reopen", {"id": "c1", "own_copy": True}] in steps
    _data, _ask, steps = _page("alt", "reopen", unsent=1)
    assert ["switch", "C:/nc/meta"] in steps


@needs_node
def test_the_page_closes_an_open_online_project_first_and_reports_a_failure():
    _data, _ask, steps = _page(True, "reopen", active=True)
    names = [e[0] for e in steps]
    assert names.index("leaving") < names.index("api/online/close") < names.index("api/root")
    data, _ask, steps = _page(True, "open", active=True, fail="api/root")
    assert ["toast", "Could not open the synced folder"] in steps and ["switch", "/before"] in steps
    assert ["dialog closed"] not in steps and data["line"] == "The project was not opened."
    _data, _ask, steps = _page(True, "reopen", stay=True)          # unsaved edits kept
    assert not any(e[0] == "api/root" for e in steps)
