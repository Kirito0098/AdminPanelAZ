"""Read-only status for AntiZapret's native list timer, plus panel task records."""

from __future__ import annotations

import json
import os
import subprocess
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models import BackgroundTask
from app.services.node_manager import get_active_adapter, get_active_node


def _query(args: list[str]) -> str:
    try:
        proc = subprocess.run(
            args,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=4,
            check=False,
            env={**os.environ, "LC_ALL": "C", "TZ": "UTC"},
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return proc.stdout if proc.returncode == 0 else ""


def timer_status() -> dict:
    timer = _query(
        [
            "systemctl",
            "show",
            "antizapret-update.timer",
            "--no-pager",
            "--property=LoadState,ActiveState,NextElapseUSecRealtime,UnitFileState",
        ]
    )
    values = dict(line.split("=", 1) for line in timer.splitlines() if "=" in line)
    next_run = None
    if values.get("NextElapseUSecRealtime"):
        try:
            next_run = datetime.strptime(values["NextElapseUSecRealtime"], "%a %Y-%m-%d %H:%M:%S UTC").isoformat()
        except ValueError:
            pass
    enabled = values.get("ActiveState") == "active" if values.get("LoadState") == "loaded" else None
    # Export only systemd outcome codes and timestamps. Service output can contain private URLs.
    lines = _query(
        [
            "journalctl",
            "--no-pager",
            "--output=json",
            "--output-fields=MESSAGE_ID,UNIT",
            "--lines=40",
            "UNIT=antizapret-update.service",
            "MESSAGE_ID=39f53479d3a045ac8e11786248231fbf",
            "MESSAGE_ID=be02cf6855d2428ba40df7e9d022f03d",
        ]
    )
    history = []
    for line in lines.splitlines():
        try:
            entry = json.loads(line)
            at = datetime.fromtimestamp(int(entry["__REALTIME_TIMESTAMP"]) / 1e6, timezone.utc).replace(tzinfo=None)
            code = entry["MESSAGE_ID"]
        except (ValueError, KeyError, TypeError, OSError, OverflowError):
            continue
        if code not in ("39f53479d3a045ac8e11786248231fbf", "be02cf6855d2428ba40df7e9d022f03d"):
            continue
        history.append({"at": at.isoformat(), "status": "completed" if code.startswith("39f") else "failed"})
    return {"enabled": enabled, "next_run": next_run, "history": history}


def update_status(db: Session) -> dict:
    node_id = get_active_node(db).id
    adapter = get_active_adapter(db)
    try:
        status = adapter.get_antizapret_update_status()
    except HTTPException as exc:
        if exc.status_code != 404:
            raise
        # Older node agents only exposed the enabled flag alongside OpenVPN settings.
        from app.services.openvpn_tuning import OpenVpnTuningUnsupportedError

        try:
            status = {"enabled": adapter.get_openvpn_tuning().get("update_timer")}
        except OpenVpnTuningUnsupportedError:
            status = {}
    tasks = (
        db.query(BackgroundTask)
        .filter_by(
            task_type="run_doall",
            subject_key=f"node:{node_id}:lists",
        )
        .order_by(BackgroundTask.created_at.desc())
        .limit(40)
    )
    runs = [
        {
            "at": (t.finished_at or t.created_at).isoformat(),
            "status": t.status,
            "manual": True,
            "detail": (t.error or t.message or "")[:300],
        }
        for t in tasks
    ]
    runs.extend(status.get("history", []))
    runs.sort(key=lambda r: r["at"], reverse=True)
    return {"node_id": node_id, "enabled": status.get("enabled"), "next_run": status.get("next_run"), "history": runs}
