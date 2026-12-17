"""One-time invitation links: the owner types a name, the person sets a password."""

from __future__ import annotations

import pytest

from conftest import PROTOCOL_HEADERS, auth, create_user, login, put_member
from studio_server import db


@pytest.fixture
def pid(client, admin_headers):
    return client.post("/api/projects", json={"name": "Meta"}, headers=admin_headers).json()["id"]


def invite(client, headers, pid, name="Anna Berger", **extra):
    r = client.post(f"/api/p/{pid}/invites", json={"display_name": name, **extra}, headers=headers)
    assert r.status_code == 201, r.text
    return r.json()


def test_a_name_is_enough_and_the_account_has_no_password_yet(client, admin_headers, pid):
    made = invite(client, admin_headers, pid)
    m = made["member"]
    assert (m["username"], m["display_name"], m["tags"], m["status"]) == (
        "anna.berger", "Anna Berger", ["AB"], "invited")
    assert "coding" in m["tasks"] and "settle" in m["tasks"]
    assert made["invite"]["path"] == f"/join/{made['invite']['token']}"
    for pw in ("", "anna", "x" * 12):
        r = client.post("/api/auth/login", json={"username": "anna.berger", "password": pw})
        assert r.status_code == 401
    second = invite(client, admin_headers, pid, "Anna Berger")["member"]
    assert second["username"] == "anna.berger2" and second["tags"] != ["AB"]


def test_a_new_person_never_gets_the_tag_of_existing_files(client, cfg, admin_headers, pid):
    conn = db.connect(cfg.data_dir)
    conn.execute("INSERT INTO files (project_id, path, kind, tag) VALUES (?, ?, 'owned', 'AB')",
                 (pid, "Codings/Smith (2020) - AB.json"))
    conn.close()
    assert invite(client, admin_headers, pid)["member"]["tags"] == ["ABE"]
    assert invite(client, admin_headers, pid, "Sam Bo")["member"]["tags"] != ["SB"]   # AI route


def test_the_link_sets_the_password_once(client, admin_headers, pid):
    made = invite(client, admin_headers, pid)
    token = made["invite"]["token"]
    info = client.get(f"/api/invites/{token}", headers=PROTOCOL_HEADERS).json()
    assert (info["project"], info["username"]) == ("Meta", "anna.berger")
    assert client.post(f"/api/invites/{token}", json={"password": "short"}).status_code == 400
    r = client.post(f"/api/invites/{token}", json={"password": "long enough"})
    assert r.status_code == 200 and r.json()["project_id"] == pid
    assert client.get("/api/auth/me", headers=auth(r.json()["token"])).json()["projects"][0]["id"] == pid
    assert client.post(f"/api/invites/{token}", json={"password": "another one"}).status_code == 404
    login(client, "anna.berger", "long enough")
    members = client.get(f"/api/p/{pid}/members", headers=admin_headers).json()["members"]
    assert next(m for m in members if m["username"] == "anna.berger")["status"] == "active"
    assert client.get(f"/api/p/{pid}/invites", headers=admin_headers).json()["invites"] == []


def test_the_page_behind_the_link(client, admin_headers, pid):
    token = invite(client, admin_headers, pid, "Anna <b>Berger")["invite"]["token"]
    page = client.get(f"/join/{token}")
    assert page.status_code == 200 and "Anna &lt;b&gt;Berger" in page.text and "<b>Berger" not in page.text
    assert page.headers["referrer-policy"] == "no-referrer" and page.headers["cache-control"] == "no-store"
    r = client.post(f"/join/{token}", data={"password": "long enough", "repeat": "long enougH"})
    assert r.status_code == 400 and "not the same" in r.text
    # opening the link (a chat preview) does not use it up
    assert client.get(f"/join/{token}").status_code == 200
    r = client.post(f"/join/{token}", data={"password": "long enough", "repeat": "long enough"})
    assert r.status_code == 200 and "anna.bberger" in r.text
    assert client.get(f"/join/{token}").status_code == 404
    login(client, "anna.bberger", "long enough")


def test_the_owner_can_show_renew_and_withdraw_the_link(client, admin_headers, pid):
    made = invite(client, admin_headers, pid)
    uid, first = made["member"]["user_id"], made["invite"]["token"]
    listed = client.get(f"/api/p/{pid}/invites", headers=admin_headers).json()["invites"]
    assert [(r["user_id"], r["token"]) for r in listed] == [(uid, first)]
    new = client.post(f"/api/p/{pid}/invites/{uid}", headers=admin_headers).json()["invite"]["token"]
    assert client.get(f"/api/invites/{first}").status_code == 404
    assert client.get(f"/api/invites/{new}").status_code == 200
    client.delete(f"/api/p/{pid}/invites/{uid}", headers=admin_headers)
    assert client.get(f"/api/invites/{new}").status_code == 404


def test_an_expired_link_is_refused(client, cfg, admin_headers, pid):
    token = invite(client, admin_headers, pid)["invite"]["token"]
    conn = db.connect(cfg.data_dir)
    conn.execute("UPDATE invites SET expires = '2020-01-01T00:00:00Z'")
    conn.close()
    assert client.post(f"/api/invites/{token}", json={"password": "long enough"}).status_code == 404
    assert client.get(f"/api/p/{pid}/invites", headers=admin_headers).json()["invites"][0]["expired"]


def test_removing_an_invited_person_frees_the_name(client, admin_headers, pid):
    made = invite(client, admin_headers, pid)
    client.delete(f"/api/p/{pid}/members/{made['member']['user_id']}", headers=admin_headers)
    assert client.get(f"/api/invites/{made['invite']['token']}").status_code == 404
    assert invite(client, admin_headers, pid)["member"]["username"] == "anna.berger"


def test_only_owners_invite_and_a_password_link_cannot_reach_further(client, cfg, admin_headers, pid, coder):
    put_member(client, admin_headers, pid, coder["id"], role="owner")
    owner = auth(login(client, "coder", "coder-password"))
    plain = invite(client, owner, pid)                     # a project owner, not a server admin
    r = client.post(f"/api/invites/{plain['invite']['token']}", json={"password": "long enough"})
    anna = auth(r.json()["token"])
    assert client.get(f"/api/p/{pid}/invites", headers=anna).status_code == 403
    assert client.post(f"/api/p/{pid}/invites", json={"display_name": "X Y"}, headers=anna).status_code == 403

    uid = plain["member"]["user_id"]
    assert client.post(f"/api/p/{pid}/invites/{uid}", headers=owner).status_code == 201  # reset
    # an account that also opens another project, or a server admin: not by a project owner
    other = client.post("/api/projects", json={"name": "Other"}, headers=admin_headers).json()["id"]
    put_member(client, admin_headers, other, uid)
    assert client.post(f"/api/p/{pid}/invites/{uid}", headers=owner).status_code == 403
    assert client.post(f"/api/p/{pid}/invites/{uid}", headers=admin_headers).status_code == 201
    boss = create_user(cfg, "boss", "boss-password", is_admin=True)
    put_member(client, admin_headers, pid, boss["id"], role="owner")
    assert client.post(f"/api/p/{pid}/invites/{boss['id']}", headers=owner).status_code == 403


def test_guessing_tokens_is_rate_limited(client):
    codes = [client.get(f"/api/invites/{'x' * 30}{i}").status_code for i in range(14)]
    assert codes[0] == 404 and codes[-1] == 429


def test_a_password_reset_ends_the_old_sessions(client, admin_headers, pid):
    made = invite(client, admin_headers, pid)
    uid = made["member"]["user_id"]
    old = client.post(f"/api/invites/{made['invite']['token']}", json={"password": "long enough"}).json()["token"]
    new = client.post(f"/api/p/{pid}/invites/{uid}", headers=admin_headers).json()["invite"]["token"]
    login(client, "anna.berger", "long enough")            # still works until the link is used
    client.post(f"/api/invites/{new}", json={"password": "a new password"})
    assert client.get("/api/auth/me", headers=auth(old)).status_code == 401
    login(client, "anna.berger", "a new password")


def test_assign_exactly_these_papers_and_start_over(client, admin_headers, pid):
    def rows():
        out = client.get(f"/api/p/{pid}/assignments?stage=coding", headers=admin_headers).json()
        return sorted((a["key"], a["tag"]) for a in out["assignments"])

    def put(tag, keys):
        return client.post(f"/api/p/{pid}/assignments/set", headers=admin_headers,
                           json={"stage": "coding", "tag": tag, "keys": keys}).json()

    assert put("AB", ["K1", "K2"])["added"] == 2
    assert put("CD", ["K2"])["added"] == 1
    r = put("AB", ["K2", "K3"])
    assert (r["added"], r["removed"]) == (1, 1)
    assert rows() == [("K2", "AB"), ("K2", "CD"), ("K3", "AB")]
    body = {"stage": "coding", "keys": ["K1", "K2", "K3"], "coders": [{"tag": "EF", "share": 1}],
            "overlap_pct": 0, "overlap_mode": "all", "seed": 1, "replace": True}
    client.post(f"/api/p/{pid}/assignments/commit", json=body, headers=admin_headers)
    assert rows() == [("K1", "EF"), ("K2", "EF"), ("K3", "EF")]


def test_shares_describe_the_final_load(client, admin_headers, pid):
    body = {"stage": "coding", "keys": [f"K{i}" for i in range(50)], "seed": 3,
            "coders": [{"tag": "AB", "share": 50}, {"tag": "CD", "share": 50}],
            "overlap_pct": 0, "overlap_mode": "pairs", "existing": {"AB": 30, "CD": 0}}
    per = client.post(f"/api/p/{pid}/assignments/preview", json=body, headers=admin_headers).json()["per_coder"]
    assert per == {"AB": 10, "CD": 40}


def test_an_invited_person_gets_every_task_but_the_analysis_right_unless_asked(client, admin_headers, pid):
    m = invite(client, admin_headers, pid)["member"]
    assert "analysis" not in m["tasks"] and "coding" in m["tasks"]
    granted = invite(client, admin_headers, pid, "Bea Cole", tasks=["coding", "analysis"])["member"]
    assert granted["tasks"] == ["coding", "analysis"]
