"""Where an online project's analysis runs.

A studio-server project runs it on the server unless the user opts in; a
Nextcloud / Sync+Share project has no server, so it always runs on this
machine (reported 2026-12-09: "this is an online project" on the owner's
computer that holds every file).
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

import studio_state
from studio_state import S


@pytest.fixture
def online(monkeypatch):
    monkeypatch.delenv("CODING_STUDIO_RUN_ANALYSIS", raising=False)
    monkeypatch.setattr(studio_state, "load_config", lambda: {})

    def open_(backend):
        monkeypatch.setattr(S, "online", True, raising=False)
        monkeypatch.setattr(S, "store", SimpleNamespace(client=SimpleNamespace(backend=backend)),
                            raising=False)
    return open_


def test_a_nextcloud_project_runs_its_analysis_here(online):
    online("nextcloud")
    assert studio_state.online_project_has_server() is False
    assert studio_state.run_analysis_locally() is True


def test_a_server_project_runs_it_on_the_server_unless_asked(online, monkeypatch):
    online("server")
    assert studio_state.online_project_has_server() is True
    assert studio_state.run_analysis_locally() is False
    monkeypatch.setattr(studio_state, "load_config",
                        lambda: {studio_state.RUN_ANALYSIS_KEY: True})
    assert studio_state.run_analysis_locally() is True


def test_the_run_is_not_refused_for_a_nextcloud_project(online, monkeypatch):
    import analysis_lib

    online("nextcloud")
    fetched = []
    S.store.prefetch_analysis = lambda blocking=True: fetched.append(blocking)
    monkeypatch.setitem(analysis_lib._analysis_run, "running", True)   # stop before any script
    assert analysis_lib.start_background_run("essential") == "running"
    assert fetched == [True]
