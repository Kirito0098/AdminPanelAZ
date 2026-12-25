"""Shared AppSetting key/value helpers used across routers and services."""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.models import AppSetting


def _get_setting(db: Session, key: str, default: str | None = "") -> str | None:
    row = db.query(AppSetting).filter(AppSetting.key == key).first()
    return row.value if row else default


def _set_setting(db: Session, key: str, value: str, *, commit: bool = False) -> None:
    row = db.query(AppSetting).filter(AppSetting.key == key).first()
    if row:
        row.value = value
    else:
        db.add(AppSetting(key=key, value=value))
    if commit:
        db.commit()
