"""``/api/save`` never silently overwrites a coding that changed underneath.

The client sends ``expected_version``: the token of the file its form is based
on (``null``: it loaded no file of this coder).  Local folder and online mirror.
"""

from __future__ import annotations

import glob
import json
import os

import pytest

from online.tests.conftest import PID

import app as app_module
import routes_online
from studio_state import S

CODING = "Codings/K1 - A.json"


@pytest.fixture(autouse=True)
def _isolate_app_state():
    original = S.ROOT
    routes_online.set_store(None)
    S.online = False
    S.store = None
    yield
    S.online = False
    S.store = None
    routes_online.set_store(None)
    if original and os.path.isdir(original):
        S.configure(original)


@pytest.fixture
def client():
    app_module.app.config["TESTING"] = True
    return app_module.app.test_client()


@pytest.fixture
def local(tmp_path, client):
    root = tmp_path / "project"
    (root / "Text").mkdir(parents=True)
    (root / "Text" / "K1.txt").write_text("paper text\n", encoding="utf-8")
    S.configure(str(root))
    S.refresh_keys()
    return root


def records(note):
    return [{"Study_ID": "K1_Exp1", "Rationale_Notes": note}]


def save(client, note, **extra):
    return client.post("/api/save", json={"key": "K1", "coder": "A", "records": records(note), **extra})


def saved_note(root):
    with open(os.path.join(str(root), *CODING.split("/")), encoding="utf-8") as fh:
        return json.load(fh)[0]["Rationale_Notes"]


def write_elsewhere(root, note, **dump):
    with open(os.path.join(str(root), *CODING.split("/")), "w", encoding="utf-8") as fh:
        json.dump(records(note), fh, **dump)


def test_versions_chain_from_load_and_save(client, local):
    first = save(client, "one", expected_version=None).get_json()
    assert first["ok"] and first["version"]
    loaded = client.get("/api/coding/K1/A").get_json()
    assert loaded["version"] == first["version"]
    second = save(client, "two", expected_version=loaded["version"]).get_json()
    assert second["ok"] and second["version"] != first["version"]
    assert saved_note(local) == "two"


def test_a_change_on_disk_is_not_overwritten(client, local):
    version = save(client, "mine", expected_version=None).get_json()["version"]
    write_elsewhere(local, "theirs")
    resp = save(client, "mine, edited", expected_version=version)
    body = resp.get_json()
    assert resp.status_code == 409 and body["conflict"] and not body["ok"]
    assert saved_note(local) == "theirs"
    # "keep mine": replace exactly the version that was reported
    assert save(client, "mine, edited", expected_version=body["version"]).get_json()["ok"]
    assert saved_note(local) == "mine, edited"


def test_a_file_the_form_never_saw_is_not_overwritten(client, local):
    os.makedirs(local / "Codings", exist_ok=True)
    write_elsewhere(local, "theirs")
    assert save(client, "mine", expected_version=None).status_code == 409
    assert saved_note(local) == "theirs"


def test_a_deleted_file_is_not_silently_recreated(client, local):
    version = save(client, "mine", expected_version=None).get_json()["version"]
    os.remove(local / "Codings" / "K1 - A.json")
    resp = save(client, "mine, edited", expected_version=version)
    assert resp.status_code == 409 and resp.get_json()["version"] is None
    assert not os.path.exists(local / "Codings" / "K1 - A.json")


def test_same_content_in_another_layout_is_no_conflict(client, local):
    version = save(client, "mine", expected_version=None).get_json()["version"]
    write_elsewhere(local, "mine", indent=None, sort_keys=True)     # a sync writing it again
    assert save(client, "mine, edited", expected_version=version).get_json()["ok"]


def test_saving_what_is_already_there_is_no_conflict(client, local):
    save(client, "mine", expected_version=None)
    # the answer of the first save was lost: the client still says "no file"
    assert save(client, "mine", expected_version=None).get_json()["ok"]


def test_without_a_version_the_save_is_unchecked(client, local):
    save(client, "one")
    write_elsewhere(local, "theirs")
    assert save(client, "two").get_json()["ok"]
    assert saved_note(local) == "two"


def test_conflict_while_closing_keeps_a_recovery_copy(client, local):
    version = save(client, "mine", expected_version=None).get_json()["version"]
    write_elsewhere(local, "theirs")
    assert save(client, "last words", expected_version=version, unload=True).status_code == 409
    assert saved_note(local) == "theirs"
    kept = glob.glob(os.path.join(S.TEMP, "codingstudio_recovery", "K1 - A - *.json"))
    assert len(kept) == 1
    with open(kept[0], encoding="utf-8") as fh:
        assert json.load(fh)[0]["Rationale_Notes"] == "last words"


def test_a_change_pulled_by_the_online_mirror_is_a_conflict(client, make_node):
    here = make_node("a")
    routes_online.set_store(here.store)
    assert client.post("/api/online/open", json={"project_id": PID}).status_code == 200
    client.post("/api/online/sync")
    version = save(client, "mine", expected_version=None).get_json()["version"]
    here.tick()

    other = make_node("a")                       # the same coder on another machine
    other.tick()
    other.write(CODING, records("from the other machine"))
    other.tick()

    # a push alone must not change the version of what was saved here
    assert client.get("/api/coding/K1/A").get_json()["version"] == version
    here.tick()
    resp = save(client, "mine, edited", expected_version=version)
    assert resp.status_code == 409, resp.get_json()
    assert saved_note(here.root) == "from the other machine"
