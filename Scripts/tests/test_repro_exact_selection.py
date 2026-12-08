"""The runners can be given exact study keys.

``--only`` matches substrings ("Cook et al. (2024)" also selects "Pennycook et
al. (2024)"); ``--keys-file`` selects exactly.  Each runner is loaded from a copy
inside a temporary project, so every path it touches is the fixture's, and the
per-study execution is mocked: no harmonizer or reproducer runs.
"""

from __future__ import annotations

import importlib.util
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parent.parent
KEY = "Cook et al. (2024)"
OTHER = "Pennycook et al. (2024)"


@pytest.fixture
def project(tmp_path, monkeypatch):
    # the runners set tempfile.tempdir on import
    monkeypatch.setattr(tempfile, "tempdir", tempfile.tempdir)
    monkeypatch.setattr(sys, "path", list(sys.path))
    root = tmp_path / "proj"
    for key in (KEY, OTHER):
        folder = root / "Datasets" / key
        folder.mkdir(parents=True)
        (folder / "harmonizer.py").write_text("raise SystemExit(9)\n", encoding="utf-8")
        (folder / (key + " - reproduction.py")).write_text("raise SystemExit(9)\n",
                                                           encoding="utf-8")
    (root / "Scripts" / "analysis").mkdir(parents=True)
    (tmp_path / "keys.txt").write_text(KEY + "\n\n", encoding="utf-8")
    (tmp_path / "none.txt").write_text("", encoding="utf-8")
    return root


def _load(project, relative):
    target = project / "Scripts" / relative
    shutil.copy(SCRIPTS / relative, target)
    spec = importlib.util.spec_from_file_location("exact_" + target.stem, target)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_run_reproducers_takes_exact_keys(project, monkeypatch):
    rr = _load(project, "analysis/run_reproducers.py")
    ran = []
    monkeypatch.setattr(rr, "run_one", lambda key, *a: ran.append(key) or {})
    monkeypatch.setattr(rr, "load_log", lambda key: ("", "", 0, 0.1))

    def main(*args):
        del ran[:]
        monkeypatch.setattr(sys, "argv", ["run_reproducers.py", "--no-persist", *args])
        return rr.main()

    keys = str(project.parent / "keys.txt")
    assert main("--keys-file=" + keys) == 0
    assert ran == [KEY]
    main("--only=" + KEY)                                # the command line keeps substrings
    assert sorted(ran) == [KEY, OTHER]
    summary = project / "Results" / "reproduction_summary.xlsx"
    before = summary.read_bytes()
    assert main("--keys-file=" + str(project.parent / "none.txt")) == 0
    assert ran == [] and summary.read_bytes() == before  # empty selection: not "all"
    with pytest.raises(SystemExit):
        main("--only=x", "--keys-file=" + keys)


def test_run_harmonizers_takes_exact_keys(project, monkeypatch):
    rh = _load(project, "analysis/run_harmonizers.py")
    ran = []
    monkeypatch.setattr(rh, "run_harmonizer",
                        lambda folder: ran.append(Path(folder).name) or (True, 0, "", ""))
    assert rh.main(["--keys-file=" + str(project.parent / "keys.txt")]) == 0
    assert ran == [KEY]
    del ran[:]
    rh.main(["--only=" + KEY])
    assert sorted(ran) == [KEY, OTHER]
    del ran[:]
    assert rh.main(["--keys-file=" + str(project.parent / "none.txt")]) == 0
    assert ran == []


def test_build_repro_dossier_takes_exact_keys(project, monkeypatch):
    import build_repro_dossier as B

    for attr, name in (("DATASETS", "Datasets"), ("REPRO", "Reproduction"),
                       ("EXTRACTION", "Extraction")):
        monkeypatch.setattr(B.L, attr, str(project / name))
    assert sorted(B.enumerate_keys(only=KEY)) == [KEY, OTHER]
    assert list(B.enumerate_keys(keys=B.read_keys_file(
        project.parent / "keys.txt"))) == [KEY]
    assert B.enumerate_keys(keys=set()) == {}
