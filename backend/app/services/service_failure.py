"""Read the last failed systemd job on the node without exposing its journal."""

import subprocess
from typing import Literal


def service_failure(unit: Literal["awg-expire.service", "warper-resolve.service"]) -> dict | None:
    try:
        proc = subprocess.run(
            [
                "systemctl", "show", "--no-pager", "--timestamp=unix",
                "--property=ActiveState,Result,ExecMainStatus,ExecMainExitTimestamp", unit,
            ],
            capture_output=True, text=True, timeout=2, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode:
        return None
    fields = dict(line.split("=", 1) for line in proc.stdout.splitlines() if "=" in line)
    if fields.get("ActiveState") != "failed":
        return None
    failure: dict = {"result": fields.get("Result") or "unknown"}
    stamp = fields.get("ExecMainExitTimestamp", "").removeprefix("@")
    if stamp.isdecimal() and 0 < int(stamp) < 253402300800:
        failure["failed_at"] = int(stamp)
    code = fields.get("ExecMainStatus", "")
    if failure["result"] == "exit-code" and code.isdecimal():
        failure["exit_code"] = int(code)
    return failure
