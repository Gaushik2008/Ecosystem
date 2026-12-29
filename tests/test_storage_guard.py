"""Fail-closed encrypted-at-rest storage policy and reviewed legacy recovery."""
import json

import pytest

from jarvis_hub import cli, db, memory, model_router, preferences, screen, storage, usage


def test_default_is_compatible_but_reports_state(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_HUB_HOME", str(tmp_path))
    with db.connect() as conn:
        conn.execute("SELECT 1").fetchone()
    info = storage.storage_info()
    assert info["required"] is False and info["safe"] is True and info["blocked"] is False
    assert "ecosystem.db" in info["plaintext_files"]
    assert info["legacy_plaintext"] is True  # detected, but not blocked unless required
    assert info["encrypted"] is False


def test_required_encryption_fails_closed_before_creating_or_opening_plaintext(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_HUB_HOME", str(tmp_path))
    monkeypatch.setenv("JARVIS_HUB_REQUIRE_ENCRYPTED_STORAGE", "1")
    with pytest.raises(storage.StorageGuardError) as exc:
        with db.connect():
            pass
    assert "Encrypted storage is required" in str(exc.value)
    assert not (tmp_path / "ecosystem.db").exists()
    with pytest.raises(storage.StorageGuardError):
        memory.save_memory("private fact", category="fact", source="user")
    assert not (tmp_path / "memory.db").exists()
    with pytest.raises(storage.StorageGuardError):
        storage.save_json(tmp_path / "state.json", {"x": 1})
    assert not (tmp_path / "state.json").exists()
    info = storage.storage_info()
    assert info["required"] is True and info["safe"] is False and info["blocked"] is True


def test_legacy_plaintext_is_detected_and_recovery_is_reviewed_not_destructive(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_HUB_HOME", str(tmp_path))
    with db.connect() as conn:
        conn.execute("SELECT 1").fetchone()
    (tmp_path / "memory.db").write_bytes(b"legacy")
    monkeypatch.setenv("JARVIS_HUB_REQUIRE_ENCRYPTED_STORAGE", "1")
    info = storage.storage_info()
    assert info["legacy_plaintext"] is True and info["recovery_required"] is True
    assert sorted(info["plaintext_files"]) == ["ecosystem.db", "memory.db"]
    plan = storage.recovery_plan()
    assert plan["automatic"] is False and plan["destructive"] is False
    text = " ".join(plan["steps"]).lower()
    assert "gocryptfs" in text and "stop" in text and "backup" in text
    assert not (tmp_path / "memory.db").read_bytes().startswith(b"changed")  # untouched
    with pytest.raises(storage.StorageGuardError):
        with db.connect():
            pass


def test_storage_check_cli_is_read_only_and_explains_recovery(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("JARVIS_HUB_HOME", str(tmp_path))
    monkeypatch.setenv("JARVIS_HUB_REQUIRE_ENCRYPTED_STORAGE", "1")
    assert cli.main(["storage-check", "--json"]) == 2
    out = json.loads(capsys.readouterr().out)
    assert out["blocked"] is True and out["recovery_plan"]["automatic"] is False
    assert list(tmp_path.iterdir()) == []  # checking creates nothing
    monkeypatch.delenv("JARVIS_HUB_REQUIRE_ENCRYPTED_STORAGE")
    assert cli.main(["storage-check", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["safe"] is True


def test_other_state_reads_and_direct_writes_fail_closed_without_creating_files(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_HUB_HOME", str(tmp_path))
    monkeypatch.setenv("JARVIS_HUB_REQUIRE_ENCRYPTED_STORAGE", "1")
    calls = (
        lambda: screen.enabled(),
        lambda: screen.set_enabled(True),
        lambda: model_router.settings(),
        lambda: model_router.save(mode="fast"),
        preferences.load,
        usage.summary,
    )
    for call in calls:
        with pytest.raises(storage.StorageGuardError):
            call()
    assert not (tmp_path / "screen.json").exists()
    assert not (tmp_path / "router.json").exists()
    assert not (tmp_path / "model-usage.json").exists()
    assert list(tmp_path.iterdir()) == []


def test_mountinfo_parser_recognises_layered_encrypted_mounts():
    sample = (
        "22 1 0:21 / / rw,relatime shared:1 - ext4 /dev/nvme0n1p2 rw\n"
        "88 22 0:50 / /home/me/private rw,nosuid,nodev shared:9 - fuse.gocryptfs "
        "/home/me/.local/share/gocryptfs rw,user_id=1000\n"
    )
    mount = storage.encrypted_mount_for("/home/me/private/jarvis", mountinfo=sample)
    assert mount["fstype"] == "fuse.gocryptfs" and mount["mount"] == "/home/me/private"
    assert storage.encrypted_mount_for("/home/me/private-other", mountinfo=sample) is None
    assert storage.encrypted_mount_for("/home/me/plain", mountinfo=sample) is None
    escaped = "1 0 0:1 / / rw - ext4 /dev/x rw\n2 1 0:2 / /home/me/My\\040Vault rw - fuse.gocryptfs src rw\n"
    assert storage.encrypted_mount_for("/home/me/My Vault/x", mountinfo=escaped)["mount"] == "/home/me/My Vault"
