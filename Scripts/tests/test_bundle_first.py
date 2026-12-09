"""The packaged app never mixes bundled modules with the project's copies.

Regression for 2026-12-09: the installed 0.5.0 app imported the project's
0.6.0 ``stat_core`` (the project's Scripts/ had been put first on sys.path)
against its own bundled ``contract`` and crashed at start.
"""
import importlib
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                "coding_web"))

import studio_state  # noqa: E402


def _write(d, name, text):
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, name + ".py"), "w", encoding="utf-8") as fh:
        fh.write(text)


def test_bundled_module_wins_over_project_copy(tmp_path):
    bundle, project = str(tmp_path / "bundle"), str(tmp_path / "project")
    _write(bundle, "zz_bf_probe", "WHERE = 'bundle'\n")
    _write(project, "zz_bf_probe", "WHERE = 'project'\n")
    _write(project, "zz_bf_only_project", "WHERE = 'project'\n")
    finder = studio_state.BundleFirstFinder(bundle)
    sys.path.insert(0, project)
    sys.meta_path.insert(0, finder)
    try:
        importlib.invalidate_caches()
        assert importlib.import_module("zz_bf_probe").WHERE == "bundle"
        # a module the bundle does not have still comes from the normal search
        assert importlib.import_module("zz_bf_only_project").WHERE == "project"
    finally:
        sys.meta_path.remove(finder)
        sys.path.remove(project)
        for m in ("zz_bf_probe", "zz_bf_only_project"):
            sys.modules.pop(m, None)


def test_install_is_idempotent(tmp_path):
    before = list(sys.meta_path)
    try:
        studio_state.install_bundle_first(str(tmp_path))
        studio_state.install_bundle_first(str(tmp_path))
        added = [f for f in sys.meta_path if isinstance(f, studio_state.BundleFirstFinder)]
        assert len(added) == 1
    finally:
        sys.meta_path[:] = before
