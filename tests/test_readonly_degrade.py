"""Regression: server must survive unwritable data dirs (hosted sandboxes
mount the package tree read-only; import-time writes used to crash with
exit code 1 before the MCP handshake)."""
import os
import tempfile

from sop_mcp import trial
from sop_mcp.server import DATA_DIR, Store, _resolve_data_dir


def _unwritable_dir(tmp_path):
    """A 'directory' path that is actually a regular file: every makedirs
    / write on it raises OSError."""
    blocker = tmp_path / "not-a-dir"
    blocker.write_text("x")
    return str(blocker)


def test_store_survives_unwritable_dir(tmp_path):
    blocked = _unwritable_dir(tmp_path)
    store = Store(blocked)
    assert store.writable is False
    # ingest still works, in memory only
    res = store.ingest_folder(os.path.join(os.path.dirname(__file__), "format_samples"))
    assert res["total_documents"] >= 0
    assert not os.path.exists(os.path.join(blocked, "manifest.json"))


def test_store_normal_dir_still_writable(tmp_path):
    store = Store(str(tmp_path / "data"))
    assert store.writable is True
    store._save()  # must not raise
    assert os.path.exists(store.manifest_path)


def test_trial_license_unwritable_dir(tmp_path):
    lic = trial.get_license(_unwritable_dir(tmp_path))
    assert lic["type"] == "free-evaluation"
    assert "expires_at" in lic


def test_resolve_env_override_wins(monkeypatch, tmp_path):
    target = tmp_path / "envdir"
    monkeypatch.setenv("SOP_MCP_DATA", str(target))
    assert _resolve_data_dir() == str(target)


def test_store_with_env_pointing_to_file(tmp_path):
    # full hosted-crash simulation: DATA_DIR uncreatable -> in-memory mode
    blocker = tmp_path / "f2"
    blocker.write_text("x")
    store2 = Store(str(blocker / "sub"))
    assert store2.writable is False


def test_data_dir_resolves_writable():
    assert DATA_DIR and os.path.isdir(DATA_DIR)
