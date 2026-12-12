"""Ротация SECRET_KEY: все секреты в БД перешифровываются, все сессии завершаются."""

from __future__ import annotations

import os
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import get_settings
from app.database import Base
from app.models import AppSetting, Node, RefreshToken, User, UserRole
from app.services import secrets_rotation as sr
from app.services.crypto import decrypt_secret, encrypt_secret

OLD_KEY = "old-secret-key-0123456789-abcdefghij"
NEW_KEY = "new-secret-key-0123456789-abcdefghij"

# Каждое поле в БД, зашифрованное Fernet-ключом, выведенным из SECRET_KEY.
_TOTP_FIELDS = ("totp_secret_encrypted", "totp_backup_codes_encrypted")
_BACKUP_PASSWORD_SETTING = "backup_password_encrypted"


@pytest.fixture()
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


@pytest.fixture()
def rotate_env(tmp_path, monkeypatch):
    env_path = tmp_path / ".env"
    env_path.write_text(f"SECRET_KEY={OLD_KEY}\n")
    monkeypatch.setattr(sr, "_panel_env_path", lambda: env_path)
    monkeypatch.setenv("SECRET_KEY", OLD_KEY)
    get_settings.cache_clear()
    yield env_path
    get_settings.cache_clear()


@pytest.fixture()
def rotate(db, rotate_env):
    def _run(signing_key: str = OLD_KEY):
        token = sr._create_preview_token("secret_key", sr._hash_value(NEW_KEY), signing_key)
        return sr.SecretsRotationService().apply(
            db,
            "secret_key",
            new_value=NEW_KEY,
            preview_token=token,
            confirm=sr.CONFIRM_PHRASE,
            old_settings=SimpleNamespace(secret_key=OLD_KEY, is_production=False),
        )

    return _run


def _ssh_node(db) -> Node:
    node = Node(
        name="ssh-node",
        host="203.0.113.5",
        api_key_hash="h",
        api_key_encrypted=encrypt_secret("agent-key", OLD_KEY),
        ssh_private_key_encrypted=encrypt_secret("-----BEGIN OPENSSH PRIVATE KEY-----", OLD_KEY),
        ssh_passphrase_encrypted=encrypt_secret("phrase", OLD_KEY),
    )
    db.add(node)
    db.commit()
    return node


def test_rotation_reencrypts_ssh_transport_credentials(db, rotate):
    node = _ssh_node(db)

    rotate()

    db.refresh(node)
    assert decrypt_secret(node.api_key_encrypted, NEW_KEY) == "agent-key"
    assert decrypt_secret(node.ssh_private_key_encrypted, NEW_KEY) == "-----BEGIN OPENSSH PRIVATE KEY-----"
    assert decrypt_secret(node.ssh_passphrase_encrypted, NEW_KEY) == "phrase"


def test_rotation_reencrypts_pending_agent_key(db, rotate):
    node = Node(
        name="rotating",
        host="203.0.113.7",
        api_key_hash="h",
        api_key_encrypted=encrypt_secret("agent-key", OLD_KEY),
        api_key_pending_encrypted=encrypt_secret("next-agent-key", OLD_KEY),
    )
    db.add(node)
    db.commit()

    rotate()

    db.refresh(node)
    assert decrypt_secret(node.api_key_pending_encrypted, NEW_KEY) == "next-agent-key"


def test_rotation_ends_every_session(db, rotate):
    users = [
        User(username="admin", password_hash="x", role=UserRole.admin, is_active=True, token_version=3),
        User(username="bob", password_hash="x", role=UserRole.user, is_active=True),
    ]
    db.add_all(users)
    db.commit()
    for user in users:
        db.add(
            RefreshToken(
                user_id=user.id,
                token_hash=f"hash-{user.username}",
                family_id=f"fam-{user.username}",
                expires_at=datetime.utcnow() + timedelta(days=7),
            )
        )
    db.commit()

    rotate()

    assert db.query(RefreshToken).filter(RefreshToken.revoked.is_(False)).count() == 0
    db.expire_all()
    versions = {u.username: u.token_version for u in db.query(User).all()}
    assert versions == {"admin": 4, "bob": 1}


def test_rotation_names_the_real_panel_unit(rotate):
    result = rotate()

    assert "Перезапустите панель (sudo systemctl restart adminpanelaz)." in result["next_steps"]


def _secrets_snapshot(db) -> dict[str, str]:
    """Byte-level snapshot of every SECRET_KEY-encrypted column in the DB."""
    db.expire_all()
    snapshot: dict[str, str] = {}
    for node in db.query(Node).order_by(Node.id):
        for field in sr._NODE_ENCRYPTED_FIELDS:
            snapshot[f"node:{node.id}:{field}"] = getattr(node, field) or ""
    for user in db.query(User).order_by(User.id):
        for field in _TOTP_FIELDS:
            snapshot[f"user:{user.id}:{field}"] = getattr(user, field) or ""
    for row in db.query(AppSetting).filter(AppSetting.key == _BACKUP_PASSWORD_SETTING):
        snapshot[f"setting:{row.key}"] = row.value or ""
    return snapshot


def test_rotation_aborts_without_touching_anything_when_a_secret_is_unreadable(db, rotate, rotate_env):
    healthy = _ssh_node(db)
    broken = Node(
        name="broken",
        host="203.0.113.9",
        api_key_hash="h",
        api_key_encrypted="not-a-fernet-token",
    )
    admin = User(username="admin", password_hash="x", role=UserRole.admin, is_active=True, token_version=3)
    db.add_all([broken, admin])
    db.commit()
    before = _secrets_snapshot(db)
    env_before = rotate_env.read_text(encoding="utf-8")

    with pytest.raises(ValueError) as excinfo:
        rotate()

    message = str(excinfo.value)
    assert f"узел #{broken.id}: api_key_encrypted" in message
    assert f"узел #{healthy.id}:" not in message
    assert rotate_env.read_text(encoding="utf-8") == env_before
    assert _secrets_snapshot(db) == before
    db.refresh(admin)
    assert admin.token_version == 3


def test_rotation_reencrypts_every_secret_store(db, rotate, rotate_env):
    node = Node(
        name="all-fields",
        host="203.0.113.11",
        api_key_hash="h",
        api_key_encrypted=encrypt_secret("agent-key", OLD_KEY),
        api_key_pending_encrypted=encrypt_secret("next-agent-key", OLD_KEY),
        ssh_private_key_encrypted=encrypt_secret("-----BEGIN OPENSSH PRIVATE KEY-----", OLD_KEY),
        ssh_passphrase_encrypted=encrypt_secret("phrase", OLD_KEY),
    )
    admin = User(
        username="admin",
        password_hash="x",
        role=UserRole.admin,
        is_active=True,
        totp_secret_encrypted=encrypt_secret("JBSWY3DPEHPK3PXP", OLD_KEY),
        totp_backup_codes_encrypted=encrypt_secret('["AAAA1111"]', OLD_KEY),
    )
    db.add_all([node, admin])
    db.add(AppSetting(key=_BACKUP_PASSWORD_SETTING, value=encrypt_secret("backup-pass", OLD_KEY)))
    db.commit()

    result = rotate()

    assert result["reencrypt_stats"] == {"nodes": 1, "totp_users": 1, "backup_password": 1, "errors": 0}
    db.expire_all()
    assert decrypt_secret(node.api_key_encrypted, NEW_KEY) == "agent-key"
    assert decrypt_secret(node.api_key_pending_encrypted, NEW_KEY) == "next-agent-key"
    assert decrypt_secret(node.ssh_private_key_encrypted, NEW_KEY) == "-----BEGIN OPENSSH PRIVATE KEY-----"
    assert decrypt_secret(node.ssh_passphrase_encrypted, NEW_KEY) == "phrase"
    assert decrypt_secret(admin.totp_secret_encrypted, NEW_KEY) == "JBSWY3DPEHPK3PXP"
    assert decrypt_secret(admin.totp_backup_codes_encrypted, NEW_KEY) == '["AAAA1111"]'
    backup_password = db.query(AppSetting).filter(AppSetting.key == _BACKUP_PASSWORD_SETTING).one()
    assert decrypt_secret(backup_password.value, NEW_KEY) == "backup-pass"
    assert rotate_env.read_text(encoding="utf-8") == f"SECRET_KEY={NEW_KEY}\n"
    assert admin.token_version == 1


def test_apply_rejects_a_preview_token_signed_with_the_target_key(db, rotate):
    _ssh_node(db)

    with pytest.raises(ValueError, match="preview token"):
        rotate(signing_key=NEW_KEY)


def test_apply_endpoint_reports_an_unreadable_secret_as_400(db, rotate_env):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.auth import require_admin
    from app.database import get_db
    from app.routers import security as security_router

    db.add(Node(name="broken", host="203.0.113.13", api_key_hash="h", api_key_encrypted="garbage"))
    db.commit()
    token = sr._create_preview_token("secret_key", sr._hash_value(NEW_KEY), OLD_KEY)

    app = FastAPI()
    app.include_router(security_router.router, prefix="/api")
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[require_admin] = lambda: User(id=1, username="admin", role=UserRole.admin)

    response = TestClient(app).post(
        "/api/security/secrets-rotation/apply",
        json={
            "secret_id": "secret_key",
            "new_value": NEW_KEY,
            "preview_token": token,
            "confirm": sr.CONFIRM_PHRASE,
        },
    )

    assert response.status_code == 400
    assert "Ротация отменена" in response.json()["detail"]
    assert rotate_env.read_text(encoding="utf-8") == f"SECRET_KEY={OLD_KEY}\n"


def test_env_write_failure_after_commit_keeps_the_db_on_the_new_key(db, rotate, rotate_env, monkeypatch):
    node = _ssh_node(db)
    real_replace = os.replace

    def failing_replace(src, dst, *args, **kwargs):
        if Path(dst) == rotate_env:
            raise OSError("no space left on device")
        return real_replace(src, dst, *args, **kwargs)

    monkeypatch.setattr(os, "replace", failing_replace)

    with pytest.raises(sr.SecretsRotationEnvWriteError):
        rotate()

    db.refresh(node)
    assert decrypt_secret(node.api_key_encrypted, NEW_KEY) == "agent-key"
    assert rotate_env.read_text(encoding="utf-8") == f"SECRET_KEY={OLD_KEY}\n"
