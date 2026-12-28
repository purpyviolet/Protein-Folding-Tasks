"""Build container input and validate the separate action/child result envelope."""
import hashlib
import json
import math
from pathlib import Path
import re
import uuid

from harness_child_runner import (
    VERSION, PREFIX, MAX_CHILDREN, MAX_SOURCE, CHILD_OUTPUT, ACTION_OUTPUT,
)
from harness_python_preflight import VERSION as PREFLIGHT_VERSION


def build(code, seconds, action_id, *, child_preflight=None):
    if (not isinstance(code, str) or not 0 < len(code.encode()) <= MAX_SOURCE
            or type(seconds) not in (int, float) or not math.isfinite(seconds)
            or not 0 < seconds <= 180
            or not isinstance(action_id, str)
            or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", action_id)):
        raise ValueError("Invalid bounded container action")
    if child_preflight not in (None, PREFLIGHT_VERSION):
        raise ValueError("Unsupported child preflight")
    payload = {"code": code, "seconds": seconds, "action_id": action_id,
               "nonce": uuid.uuid4().hex}
    if child_preflight:
        preflight_source = Path(__file__).with_name("harness_python_preflight.py").read_text(
            encoding="utf-8")
        payload.update(child_preflight_version=child_preflight,
                       child_preflight_source=preflight_source,
                       child_preflight_source_sha256=hashlib.sha256(preflight_source.encode()).hexdigest())
    runner = Path(__file__).with_name("harness_child_runner.py").read_text(encoding="utf-8")
    source = "_HARNESS_BOOTSTRAP=" + repr(json.dumps(payload)) + "\n" + runner
    identity = {k: payload[k] for k in ("nonce", "action_id")}
    identity.update(code_sha256=hashlib.sha256(code.encode()).hexdigest(), version=VERSION,
                    action_timeout_seconds=seconds)
    if child_preflight:
        identity.update({key: payload[key] for key in
                         ("child_preflight_version", "child_preflight_source_sha256")})
    return source, identity


def preflight_version(identity):
    selected = identity.get("child_preflight_version")
    source_hash = identity.get("child_preflight_source_sha256")
    if selected is None and source_hash is None:
        return None
    if (selected != PREFLIGHT_VERSION or not isinstance(source_hash, str)
            or not re.fullmatch(r"[a-f0-9]{64}", source_hash)):
        raise ValueError("Unsupported or incomplete child preflight identity")
    return selected


def parse(stdout, command_returncode, identity):
    if type(command_returncode) is not int or not isinstance(stdout, str):
        raise ValueError("Actual container command result required")
    prefix = PREFIX + identity["nonce"] + ":"
    preflight = preflight_version(identity)
    if not stdout.strip() and command_returncode in (124, 137, -9, -15):
        return {"returncode": command_returncode, "stdout": "", "stderr": "",
                "child_supervision": {
                    **identity, "available": False,
                    "reason": "Action terminated without a final observation envelope",
                    "coverage": "unknown", "calls": None,
                    "helper_observations_are_os_attestation": False}}
    if len(stdout.encode()) > 4_000_000 or not stdout.startswith(prefix):
        raise ValueError("Missing or oversized action observation envelope")
    try:
        record = json.loads(stdout[len(prefix):])
    except (ValueError, RecursionError):
        raise ValueError("Malformed action observation envelope") from None
    if (not isinstance(record, dict) or any(record.get(k) != v for k, v in identity.items())
            or type(record.get("returncode")) is not int
            or record["returncode"] != command_returncode
            or not 0 <= record["returncode"] <= 255
            or record.get("coverage") != "explicit_helper_calls_only"
            or record.get("helper_observations_are_os_attestation") is not False):
        raise ValueError("Action observation identity, status or coverage differs")
    _duration(record.get("elapsed_seconds"))
    children = record.get("children")
    if (record.get("child_preflight_version") != identity.get("child_preflight_version")
            or record.get("child_preflight_source_sha256") !=
            identity.get("child_preflight_source_sha256")):
        raise ValueError("Child preflight identity differs")
    validate_children(children, identity["action_timeout_seconds"], child_preflight=preflight)
    _outputs(record, ACTION_OUTPUT)
    return {
        "returncode": record["returncode"], "stdout": record["stdout"],
        "stderr": record["stderr"],
        "child_supervision": {
            **identity, "available": True, "coverage": "explicit_helper_calls_only",
            "helper_observations_are_os_attestation": False, "calls": children,
            "stdout_bytes": record["stdout_bytes"], "stderr_bytes": record["stderr_bytes"],
            "stdout_truncated": record["stdout_truncated"],
            "stderr_truncated": record["stderr_truncated"],
        },
    }


def validate_children(children, seconds, *, child_preflight=None):
    """Validate the helper-call schema without treating it as OS attestation."""
    _duration(seconds, positive=True)
    if child_preflight not in (None, PREFLIGHT_VERSION):
        raise ValueError("Unsupported child preflight")
    if seconds > 180:
        raise ValueError("Child observations exceed the action budget")
    if not isinstance(children, list) or len(children) > MAX_CHILDREN:
        raise ValueError("Invalid explicit child observations")
    for number, child in enumerate(children, start=1):
        if (not isinstance(child, dict) or type(child.get("child_id")) is not int
                or child["child_id"] != number
                or not isinstance(child.get("code_sha256"), str)
                or not re.fullmatch(r"[a-f0-9]{64}", child["code_sha256"])
                or not isinstance(child.get("status"), str)
                or child["status"] not in (
                    {"completed", "launch_failed", "interrupted", "preflight_rejected"}
                    if child_preflight else {"completed", "launch_failed", "interrupted"})
                or type(child.get("timed_out")) is not bool
                or (child.get("returncode") is not None and type(child["returncode"]) is not int)
                or (child["status"] == "completed" and type(child["returncode"]) is not int)
                or (child["status"] == "launch_failed" and child["returncode"] is not None)
                or (child["status"] == "launch_failed" and child["timed_out"])):
            raise ValueError("Invalid child identity or actual exit observation")
        if child_preflight:
            _preflight_child(child)
        elif "execution_started" in child or "preflight_report" in child:
            raise ValueError("Undeclared child preflight observation")
        _duration(child.get("elapsed_seconds"))
        requested = _duration(child.get("requested_timeout_seconds"), positive=True)
        effective = _duration(child.get("effective_timeout_seconds"), positive=True)
        if effective > min(requested, seconds):
            raise ValueError("Child timeout exceeds the action or requested budget")
        _outputs(child, CHILD_OUTPUT)


def _preflight_child(child):
    started, report, status = (child.get("execution_started"),
                               child.get("preflight_report"), child["status"])
    if type(started) is not bool:
        raise ValueError("Missing actual child launch observation")
    if report is None and status == "interrupted" and not started:
        if child["returncode"] is None and child["timed_out"] is False:
            return
    if (not isinstance(report, dict) or report.get("version") != PREFLIGHT_VERSION
            or report.get("source_sha256") != child["code_sha256"]
            or type(report.get("accepted")) is not bool
            or report.get("executed") is not False
            or report.get("executor_receipt") is not False):
        raise ValueError("Invalid child preflight report")
    if status == "preflight_rejected":
        if (started or report["accepted"] or child["returncode"] is not None
                or child["timed_out"] or any(child[key] for key in (
                    "stdout", "stderr", "stdout_bytes", "stderr_bytes"))):
            raise ValueError("Static rejection must not invent a child process result")
    elif status == "interrupted" and not started:
        if child["returncode"] is not None or child["timed_out"]:
            raise ValueError("Unlaunched interrupted child cannot have an exit status")
    elif not report["accepted"] or started != (status != "launch_failed"):
        raise ValueError("Child launch disagrees with its preflight")


def _duration(value, *, positive=False):
    if (type(value) not in (int, float) or not math.isfinite(value)
            or value < 0 or (positive and value == 0)):
        raise ValueError("Invalid finite duration observation")
    return value


def _outputs(record, limit):
    for key in ("stdout", "stderr"):
        if (not isinstance(record.get(key), str)
                or type(record.get(key + "_bytes")) is not int or record[key + "_bytes"] < 0
                or type(record.get(key + "_truncated")) is not bool
                or len(record[key].encode()) > limit * 3
                or record[key + "_truncated"] != (record[key + "_bytes"] > limit)):
            raise ValueError("Invalid bounded output observation")
