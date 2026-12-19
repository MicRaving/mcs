"""The project settings: one page, in the owner's order, in the owner's words.

Owner reports of 2026-11-26 and 2026-12-01: two lists of the same people, a
share link that could not be created any more, a second button for the same
page, and words only the developer understands.
"""

import re
from pathlib import Path

STATIC = Path(__file__).resolve().parent.parent / "static"


def _text(name: str) -> str:
    return (STATIC / name).read_text(encoding="utf-8", errors="replace")


def test_settings_has_one_project_entry_and_no_second_button():
    html = _text("index.html")
    assert html.count('data-section="admin"') == 1
    assert 'id="st-panel-admin"' in html and 'id="st-admin-body"' in html
    assert 'data-section="project"' in html and 'data-section="updates"' in html
    for name in ("index.html", "online.js", "online.css", "admin_online.js", "settings.js"):
        assert "online-admin-btn" not in _text(name), name
        assert "cs:online-admin-open" not in _text(name), name


def test_the_cards_follow_the_agreed_order():
    js = _text("admin_online.js")
    # the Authors card (author workspaces, 2026-12-19) exists in Nextcloud projects only
    order = re.search(r"replaceChildren\(\s*generalCard\(\), collaboratorsCard\(\), "
                      r"\.\.\.\(data\.kind === \"nextcloud\" \? \[authorsCard\(\)\] : \[\]\),\s*"
                      r"overlapCard\(\), runCard\(\), auditCard\(\)\)", js)
    assert order, "card order changed"
    ids = re.findall(r'card\("(\w+)"', js)
    assert ids == ["general", "collaborators", "authors", "overlap", "run", "audit"]
    general = js[js.index("function generalCard"):js.index("function limitsBlock")]
    assert "VISIBILITY.map" in general and "publishBlock()" in general


def test_nothing_on_the_page_is_hidden_without_a_way_back():
    """The share link vanished because its section was hidden and never shown."""
    js = _text("admin_online.js")
    assert "folder.hidden" not in js and "data-section" not in js
    # the block is always part of a Nextcloud project's collaborators
    assert 'data.kind === "nextcloud" ? shareLinkBlock() : null' in js
    assert "Create share link" in js


def test_each_person_has_role_share_papers_and_invitation():
    js = _text("admin_online.js")
    row = js[js.index("function memberRow"):js.index("function putMember")]
    for needle in ('["coder", "Coder"]', '["owner", "Owner"]', "Share of papers for",
                   "Assign papers…", "Invitation link", "papersDialog(m)", "showInvitation(m)"):
        assert needle in row, needle
    # tags are derived, not asked for
    invite = js[js.index("function inviteDialog"):js.index("function inviteUrl")]
    assert "tag" not in invite.lower().replace("tags: []", "")
    # and the manual assignment can be searched
    papers = js[js.index("async function papersDialog"):js.index("function attachLinkForm")]
    assert 'type: "search"' in papers and "assignments/set" in papers


def test_an_invitation_is_a_link_not_an_email_text():
    js = _text("admin_online.js")
    assert "Copy link" in js and "Copy invitation" in js
    assert "e-mail" not in js.lower() and "passphrase" not in js.lower()
    assert "initial password" not in js.lower()


def test_no_developer_words_on_the_page():
    js = re.sub(r"//[^\n]*|/\*.*?\*/", "", _text("admin_online.js"), flags=re.S)
    for word in ("Lock TTL", "lease (", "Pair matrix", "run_id:", "source_root\",", "Force release"):
        assert word not in js, word


def test_the_online_panel_does_not_talk_itself_down():
    js = _text("online.js")
    assert not re.search(r"best.effort|honour.system|Guarantees", js, flags=re.I)
    # taking papers offline lives in the cache card
    grid = js[js.index('id: "online-card-state"'):js.index('id: "online-card-conflicts"')]
    assert grid.index("online-card-cache") < grid.index("online-card-offline")


def test_a_coder_and_a_local_project_get_an_explanation():
    js = _text("settings.js")
    assert "function renderMyAccess" in js
    assert "on this computer only" in js
