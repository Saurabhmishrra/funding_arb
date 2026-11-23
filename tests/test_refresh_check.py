from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _setup(tmp_path: Path, build_ok: bool = True) -> Path:
    script = tmp_path / "refresh_check.sh"
    shutil.copy(ROOT / "refresh_check.sh", script)
    script.chmod(0o755)
    (tmp_path / "snapshots").mkdir()
    (tmp_path / "snapshots" / "2026-11.jsonl").write_text('{"a": 1}\n')
    code = (
        "import pathlib, sys\n"
        f"if not {build_ok}:\n    sys.exit(1)\n"
        "pathlib.Path('out').mkdir(exist_ok=True)\n"
        "pathlib.Path('out/artifact.html').write_text('<html></html>')\n"
    )
    (tmp_path / "make_dashboard.py").write_text(code)
    return script


def _run(script: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([str(script), *args], capture_output=True, text=True)


def test_changed_does_not_mark_published(tmp_path):
    script = _setup(tmp_path)
    r = _run(script)
    assert r.stdout.startswith("CHANGED")
    assert r.returncode == 0
    assert not (tmp_path / "out" / ".last_published").exists()
    assert (tmp_path / "out" / ".pending_publish").exists()


def test_mark_published_then_unchanged(tmp_path):
    script = _setup(tmp_path)
    assert _run(script).stdout.startswith("CHANGED")
    m = _run(script, "--mark-published")
    assert m.stdout.strip() == "MARKED"
    assert m.returncode == 0
    assert _run(script).stdout.startswith("UNCHANGED")


def test_failed_publish_retries_next_hour(tmp_path):
    script = _setup(tmp_path)
    assert _run(script).stdout.startswith("CHANGED")
    assert _run(script).stdout.startswith("CHANGED")


def test_genfail_when_build_fails(tmp_path):
    script = _setup(tmp_path, build_ok=False)
    r = _run(script)
    assert r.stdout.strip() == "GENFAIL"
    assert r.returncode == 1
    assert not (tmp_path / "out" / ".pending_publish").exists()


def test_mark_without_pending_fails(tmp_path):
    script = _setup(tmp_path)
    r = _run(script, "--mark-published")
    assert r.stdout.strip() == "NOTHING PENDING"
    assert r.returncode == 1


def test_unknown_argument_is_rejected(tmp_path):
    script = _setup(tmp_path)
    r = _run(script, "--mark-publish")
    assert r.returncode == 2
    assert "UNKNOWN ARGUMENT: --mark-publish" in r.stderr
    assert not (tmp_path / "out" / ".pending_publish").exists()
