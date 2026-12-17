"""Who may run an online project's analysis, and where.

Owner decision (2026-12-17): in an online project - studio server **and**
Nextcloud / Sync+Share - a collaborator runs the analyses on their own
computer when the project admin granted the ``analysis`` right
(``studio_state.analysis_right``).  The owner always may; anybody else is
refused with "ask the project admin to grant the analysis right".  The old
per-user config switch decides nothing any more; ``CODING_STUDIO_RUN_ANALYSIS=1``
stays as the developer override.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

import studio_state
from online_shared import protocol
from studio_state import S


@pytest.fixture
def online(monkeypatch):
    monkeypatch.delenv("CODING_STUDIO_RUN_ANALYSIS", raising=False)
    # the retired per-user switch must not matter, even when it is on
    monkeypatch.setattr(studio_state, "load_config", lambda: {"run_analysis_locally": True})

    def open_(backend, role="coder", tasks=()):
        me = {"role": role, "tags": ["Anna"], "tasks": list(tasks)}
        monkeypatch.setattr(S, "online", True, raising=False)
        monkeypatch.setattr(S, "store", SimpleNamespace(
            client=SimpleNamespace(backend=backend), me=lambda: dict(me)), raising=False)
        return me
    return open_


BACKENDS = ("server", "nextcloud")


def test_a_local_project_always_runs_its_analysis(monkeypatch):
    monkeypatch.setattr(S, "online", False, raising=False)
    right = studio_state.analysis_right()
    assert right["allowed"] is True and right["source"] == "local"
    assert studio_state.may_run_analysis() is True


@pytest.mark.parametrize("backend", BACKENDS)
def test_a_member_without_the_right_is_refused(online, backend):
    online(backend, "coder", ["abstract", "coding", "settle", "harmonize", "reproduce"])
    right = studio_state.analysis_right()
    assert right["allowed"] is False and right["source"] == "missing"
    assert "ask the project admin to grant the analysis right" in right["reason"]
    assert studio_state.may_run_analysis() is False
    assert studio_state.run_analysis_locally() is False       # the old name asks the same question


@pytest.mark.parametrize("backend", BACKENDS)
def test_a_member_with_the_right_may_run(online, backend):
    online(backend, "coder", ["coding", protocol.ANALYSIS_TASK])
    right = studio_state.analysis_right()
    assert right == {"allowed": True, "reason": "", "source": "granted"}


@pytest.mark.parametrize("backend", BACKENDS)
def test_the_owner_always_may(online, backend):
    online(backend, "owner", [])                       # no task list at all
    assert studio_state.analysis_right()["source"] == "owner"
    assert studio_state.may_run_analysis() is True


@pytest.mark.parametrize("backend", BACKENDS)
def test_a_viewer_with_the_right_may_run_but_one_without_may_not(online, backend):
    online(backend, "viewer", [])
    assert studio_state.may_run_analysis() is False
    online(backend, "viewer", ["analysis"])
    assert studio_state.may_run_analysis() is True


def test_a_nextcloud_project_is_no_longer_ungated(online):
    online("nextcloud", "coder", ["coding"])
    assert studio_state.online_project_has_server() is False
    assert studio_state.may_run_analysis() is False


def test_the_developer_override_still_works(online, monkeypatch):
    online("server", "coder", [])
    monkeypatch.setenv("CODING_STUDIO_RUN_ANALYSIS", "1")
    assert studio_state.analysis_right()["source"] == "env"
    assert studio_state.may_run_analysis() is True


def test_no_open_store_means_no_right(monkeypatch):
    monkeypatch.delenv("CODING_STUDIO_RUN_ANALYSIS", raising=False)
    monkeypatch.setattr(S, "online", True, raising=False)
    monkeypatch.setattr(S, "store", None, raising=False)
    assert studio_state.may_run_analysis() is False


def test_the_membership_record_decides_before_the_app_state_knows_the_project():
    # OnlineStore.open asks with the fresh record, S.online may still be False
    assert studio_state.may_run_analysis_for({"role": "coder", "tasks": ["analysis"]}) is True
    assert studio_state.may_run_analysis_for({"role": "coder", "tasks": ["coding"]}) is False
    assert studio_state.may_run_analysis_for({"role": "owner", "tasks": []}) is True
    assert studio_state.may_run_analysis_for(None) is False


@pytest.mark.parametrize("backend", BACKENDS)
def test_a_run_without_the_right_is_refused_before_anything_downloads(online, monkeypatch, backend):
    import analysis_lib

    online(backend, "coder", ["coding"])
    fetched = []
    S.store.prefetch_analysis = lambda blocking=True: fetched.append(blocking)
    assert analysis_lib.start_background_run("essential") == "disabled"
    assert fetched == []
    err = analysis_lib._analysis_run["error"]
    assert "ask the project admin to grant the analysis right" in err
    assert analysis_lib._analysis_run["ok"] is False


@pytest.mark.parametrize("backend,role,tasks", [("server", "coder", ["analysis"]),
                                                ("nextcloud", "coder", ["analysis"]),
                                                ("server", "owner", [])])
def test_a_run_with_the_right_prefetches_then_runs(online, monkeypatch, backend, role, tasks):
    import analysis_lib

    online(backend, role, tasks)
    fetched = []
    S.store.prefetch_analysis = lambda blocking=True: fetched.append(blocking)
    monkeypatch.setitem(analysis_lib._analysis_run, "running", True)   # stop before any script
    assert analysis_lib.start_background_run("essential") == "running"
    assert fetched == [True]


def test_the_run_endpoint_reports_the_refusal(online, monkeypatch):
    import analysis_lib
    import routes_analysis
    from flask import Flask

    online("server", "coder", ["coding"])
    app = Flask(__name__)
    app.register_blueprint(routes_analysis.bp)
    body = app.test_client().post("/api/analysis/run", json={"kind": "full"}).get_json()
    assert body["ok"] is False and body["code"] == "analysis_right_missing"
    assert "grant the analysis right" in body["error"]
    assert not analysis_lib._analysis_run["running"]


def test_the_overview_says_why_run_is_disabled_and_what_it_downloads(online, monkeypatch):
    import routes_analysis
    from flask import Flask

    online("server", "coder", ["coding"])
    S.store.analysis_download = lambda: {"files": 4, "pending": 3, "bytes": 5 * 1024 * 1024,
                                         "local_bytes": 1024 * 1024}
    monkeypatch.setattr(routes_analysis, "_prewarm_analysis", lambda: None)
    app = Flask(__name__)
    app.register_blueprint(routes_analysis.bp)
    body = app.test_client().get("/api/analysis/overview").get_json()
    assert body["online"] is True
    assert body["right"]["allowed"] is False and "analysis right" in body["right"]["reason"]
    assert body["download"] == {"files": 4, "pending": 3, "mb": 5.0, "local_mb": 1.0}
