"""The project settings routes: one overview, one invitation vocabulary.

The studio-server half runs against the real server in ``e2e_real_server`` and
``Server/tests/test_invites.py``; here is the Nextcloud half plus the pieces
that are the same for both.
"""

from __future__ import annotations

import json
import ssl
import urllib.request

import pytest

from online import invite as invite_mod
from online import tls
from online.client import UrllibTransport
from online_shared.assign import plan_assignment
from online_shared.naming import pick_tag, slug_username
from online.tests.test_sharelink_flow import (  # noqa: F401 - fixtures
    _isolate, _join, _owner_connect, client, keyring, share)


@pytest.fixture
def owner(client, keyring, share):  # noqa: F811
    fake, url, tmp = share
    _owner_connect(client, url)
    return client, tmp


def overview(c):
    r = c.get("/api/online/admin/overview")
    assert r.status_code == 200, r.get_json()
    return r.get_json()


def invite(c, name="Chiara Conti", **extra):
    r = c.post("/api/online/admin/invite", json={"display_name": name, **extra})
    assert r.status_code == 200, r.get_json()
    return r.get_json()


def test_the_first_invitation_creates_the_share_link(owner):
    c, tmp = owner
    before = overview(c)
    assert before["kind"] == "nextcloud" and before["link"]["link"] is None
    made = invite(c)
    assert made["kind"] == "nextcloud" and "instructions" not in made
    inv = invite_mod.parse_invite(made["code"])
    assert inv["member"]["username"] == "chiara.conti" and inv["member"]["tags"] == ["CC"]
    after = overview(c)
    assert after["link"]["password_stored"] is True
    row = next(m for m in after["members"] if m["username"] == "chiara.conti")
    assert (row["status"], row["can_invite"]) == ("invitation", True)
    # shown again: the same invitation, still usable
    again = c.get(f"/api/online/admin/invite/{row['user_id']}").get_json()
    assert invite_mod.parse_invite(again["code"])["member"] == inv["member"]
    store = _join(tmp / "coder", again["code"])
    store.close()


def test_renew_and_withdraw(owner):
    c, _tmp = owner
    first = invite(c)
    uid = first["member"]["user_id"]
    new = c.post(f"/api/online/admin/invite/{uid}", json={}).get_json()
    ids = [invite_mod.parse_invite(x["code"])["member"]["invite_id"] for x in (first, new)]
    assert ids[0] != ids[1]
    assert c.delete(f"/api/online/admin/invite/{uid}").status_code == 200
    assert next(m for m in overview(c)["members"] if m["user_id"] == uid)["status"] == "withdrawn"


def test_the_owner_stays_on_the_list_and_the_last_owner_cannot_leave(owner):
    c, _tmp = owner
    invite(c)
    members = overview(c)["members"]
    me = next(m for m in members if m["me"])
    assert me["role"] == "owner" and me["user_id"] > 0
    r = c.put(f"/api/online/admin/members/{me['user_id']}", json={"role": "coder", "tags": ["X"], "tasks": []})
    assert r.status_code == 400 and "at least one owner" in r.get_json()["message"]


def test_people_with_their_own_account_are_added_by_username(owner):
    c, _tmp = owner
    made = invite(c, "Dana Dorn", account="dana", role="owner")
    assert made["kind"] == "account" and made["member"]["tags"] == ["DD"]
    assert c.post("/api/online/admin/invite",
                  json={"display_name": "Dana", "account": "DANA"}).status_code == 400
    # an invitation (no account) can never be an owner
    assert c.post("/api/online/admin/invite",
                  json={"display_name": "Eve E", "role": "owner"}).status_code == 400


def test_nextcloud_projects_can_distribute_papers(owner):
    c, _tmp = owner
    a, b = invite(c)["member"], invite(c, "Ben Beck")["member"]
    ta, tb = a["tags"][0], b["tags"][0]
    keys = [f"K{i}" for i in range(20)]
    body = {"stage": "coding", "keys": keys, "overlap_pct": 20, "overlap_mode": "pairs",
            "coders": [{"tag": ta, "share": 75}, {"tag": tb, "share": 25}]}
    plan = c.post("/api/online/admin/assignments/preview", json=body).get_json()
    assert sum(plan["per_coder"].values()) == 24
    body["seed"] = plan["params"]["seed"]
    assert c.post("/api/online/admin/assignments/commit", json=body).status_code == 200
    got = overview(c)["assigned"]
    assert {t: len(k) for t, k in got.items()} == plan["per_coder"]
    r = c.post("/api/online/admin/assignments/set",
               json={"stage": "coding", "tag": tb, "keys": ["K1", "NEW"]}).get_json()
    assert r["added"] >= 1 and sorted(overview(c)["assigned"][tb]) == ["K1", "NEW"]
    body.update(replace=True, coders=[{"tag": tb, "share": 1}], overlap_pct=0, overlap_mode="all")
    c.post("/api/online/admin/assignments/commit", json=body)
    assert sorted(overview(c)["assigned"]) == [tb]
    audit = c.get("/api/online/admin/audit").get_json()["audit"]
    assert {"member.invite", "link.create"} <= {e["action"] for e in audit}


def test_a_plan_is_the_same_on_server_and_nextcloud():
    args = (["A", "B", "C", "D"], [("X", 1), ("Y", 3)], 0, "pairs", 5)
    assert plan_assignment(*args) == plan_assignment(*args, existing={})
    assert plan_assignment(*args, existing={"Y": 100})["per_coder"] == {"X": 4, "Y": 0}


def test_names_make_usernames_and_tags():
    assert slug_username("Jürgen Bär") == "juergen.baer"
    assert slug_username("Anna", ["anna"]) == "anna2"
    assert slug_username("李") == "coder"
    assert pick_tag("Anna Berger") == "AB"
    assert pick_tag("Anna Berger", ["ab"]) == "ABE"
    assert pick_tag("Sam Bo") not in {"SB", "MM", "DS"}
    assert pick_tag("X") and pick_tag("李")
    used = set()
    for _ in range(30):
        used.add(pick_tag("Anna Berger", used))
    assert len(used) == 30


def test_a_server_link_is_found_in_a_message():
    token = "F3-hnqAKjYjVR2pAbcDEfgh_1234"
    for text in (f"https://meta.example.org/join/{token}",
                 f"Hi, please join: <https://meta.example.org/join/{token}>. Thanks"):
        assert invite_mod.parse_server_link(text) == {"server": "https://meta.example.org", "token": token}
    assert invite_mod.parse_server_link("csinvite1.abc") is None


def test_the_server_connection_uses_the_app_s_own_certificates(monkeypatch):
    """0.4.5 fixed updates and Nextcloud on the Mac, but not the studio server."""
    seen = {}

    def fake(req, timeout=None, **kw):
        seen.update(kw)
        raise OSError("stop")

    monkeypatch.setattr(urllib.request, "urlopen", fake)
    with pytest.raises(Exception):
        UrllibTransport("https://studio.example.org").request("GET", "/api/health")
    assert isinstance(seen.get("context"), ssl.SSLContext)
    assert tls.context() is not None
    seen.clear()
    with pytest.raises(Exception):
        UrllibTransport("http://127.0.0.1:1").request("GET", "/api/health")
    assert "context" not in seen


def test_members_json_never_gains_the_password(owner):
    c, tmp = owner
    made = invite(c)
    password = invite_mod.parse_invite(made["code"])["password"]
    for path in (tmp / "share" / ".studio").glob("*.json"):
        assert password not in json.dumps(json.loads(path.read_text(encoding="utf-8")))
