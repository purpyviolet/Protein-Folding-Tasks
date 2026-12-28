"""Container-only Python action runner with explicit child-call observations.

The helper observes subprocess APIs in the action process. It is not an OS
attestation or a security boundary against deliberately hostile generated code.
"""
import hashlib
import json
import math
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import traceback

VERSION = "supervised-python-children-v1"
PREFIX = "HARNESS_CHILD_RESULT_V1:"
MAX_CHILDREN = 8
MAX_SOURCE = 100_000
CHILD_OUTPUT = 16_384
ACTION_OUTPUT = 50_000


class ActionDeadline(BaseException):
    pass


def _capture(stream, limit):
    stream.flush()
    size = stream.seek(0, os.SEEK_END)
    stream.seek(0)
    return {
        "text": stream.read(limit).decode("utf-8", errors="replace"),
        "bytes": size, "truncated": size > limit,
    }


def _kill_group(process):
    if process is not None:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


def run_action(payload):
    """Called inside the restricted container; tests use fixed text fixtures only."""
    code, seconds = payload["code"], payload["seconds"]
    began = time.monotonic()
    deadline = began + seconds
    children = []
    child_preflight = payload.get("child_preflight_version")
    inspect_child = None
    if child_preflight:
        source = payload["child_preflight_source"]
        if hashlib.sha256(source.encode()).hexdigest() != payload["child_preflight_source_sha256"]:
            raise ValueError("Child preflight source identity differs")
        preflight_namespace = {"__name__": "shared_child_preflight"}
        exec(compile(source, "<shared-child-preflight>", "exec"), preflight_namespace)
        if preflight_namespace["VERSION"] != child_preflight:
            raise ValueError("Child preflight version differs")
        inspect_child = preflight_namespace["inspect_source"]
    saved_out, saved_err = os.dup(1), os.dup(2)
    original_stdout, original_stderr = sys.stdout, sys.stderr
    previous_handler = signal.getsignal(signal.SIGTERM)
    active = None

    def interrupted(signum, frame):
        raise ActionDeadline()

    def run_python(*, code, timeout):
        nonlocal active
        if (not isinstance(code, str) or not 0 < len(code.encode()) <= MAX_SOURCE
                or type(timeout) not in (int, float)
                or not math.isfinite(timeout) or timeout <= 0):
            raise ValueError("Child requires nonempty Python text and a finite positive timeout")
        if len(children) >= MAX_CHILDREN:
            raise ValueError("Explicit child-helper call limit exhausted")
        remaining = deadline - time.monotonic() - .5
        if remaining <= 0:
            raise ValueError("No action time remains for another child")
        child = {
            "child_id": len(children) + 1,
            "code_sha256": hashlib.sha256(code.encode()).hexdigest(),
            "requested_timeout_seconds": timeout,
            "effective_timeout_seconds": min(timeout, remaining),
            "status": "launch_failed", "returncode": None, "timed_out": False,
            "stdout": "", "stderr": "", "stdout_bytes": 0, "stderr_bytes": 0,
            "stdout_truncated": False, "stderr_truncated": False,
        }
        children.append(child)
        start = time.monotonic()
        if inspect_child:
            child.update(status="interrupted", execution_started=False, preflight_report=None)
            try:
                child["preflight_report"] = inspect_child(code)
            finally:
                child["elapsed_seconds"] = time.monotonic() - start
            if not child["preflight_report"]["accepted"]:
                child["status"] = "preflight_rejected"
                return dict(child)
            remaining = deadline - time.monotonic() - .5
            if remaining <= 0:
                return dict(child)
            child["effective_timeout_seconds"] = min(timeout, remaining)
            child["status"] = "launch_failed"
        with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
            try:
                active = subprocess.Popen(
                    [sys.executable, "-u", "-"], stdin=subprocess.PIPE,
                    stdout=out, stderr=err, start_new_session=True)
                if inspect_child:
                    child["execution_started"] = True
                child["status"] = "interrupted"
                try:
                    active.communicate(input=code.encode(), timeout=child["effective_timeout_seconds"])
                except subprocess.TimeoutExpired:
                    child["timed_out"] = True
                    _kill_group(active)
                    active.communicate(timeout=.5)
                child["returncode"] = active.returncode
                child["status"] = "completed"
            except ActionDeadline:
                raise
            except Exception as exc:
                child["exception_type"] = type(exc).__name__
            finally:
                # A Python child may have left descendants even after a clean exit.
                _kill_group(active)
                if active is not None:
                    try:
                        active.wait(timeout=.5)
                        child["returncode"] = active.returncode
                    except subprocess.TimeoutExpired:
                        child["status"] = "interrupted"
                for name, stream in (("stdout", out), ("stderr", err)):
                    observed = _capture(stream, CHILD_OUTPUT)
                    child[name] = observed["text"]
                    child[name + "_bytes"] = observed["bytes"]
                    child[name + "_truncated"] = observed["truncated"]
                child["elapsed_seconds"] = time.monotonic() - start
                active = None
        return dict(child)

    # FD capture also retains raw subprocess output, unlike redirect_stdout().
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        original_stdout.flush()
        original_stderr.flush()
        os.dup2(out.fileno(), 1)
        os.dup2(err.fileno(), 2)
        signal.signal(signal.SIGTERM, interrupted)
        returncode = 0
        try:
            namespace = {"__name__": "__main__", "__file__": "<execute_python>",
                         "harness_run_python": run_python}
            exec(compile(code, "<execute_python>", "exec"), namespace)
        except ActionDeadline:
            returncode = 124
        except SystemExit as exc:
            if exc.code is None:
                returncode = 0
            elif type(exc.code) is int:
                returncode = exc.code if 0 <= exc.code <= 255 else 1
            else:
                print(str(exc.code), file=original_stderr)
                returncode = 1
        except BaseException:
            traceback.print_exc(file=original_stderr)
            returncode = 1
        finally:
            signal.signal(signal.SIGTERM, previous_handler)
            original_stdout.flush()
            original_stderr.flush()
            os.dup2(saved_out, 1)
            os.dup2(saved_err, 2)
            sys.stdout, sys.stderr = original_stdout, original_stderr
            os.close(saved_out)
            os.close(saved_err)
        stdout, stderr = _capture(out, ACTION_OUTPUT), _capture(err, ACTION_OUTPUT)
    record = {
        "version": VERSION, "action_id": payload["action_id"], "nonce": payload["nonce"],
        "code_sha256": hashlib.sha256(code.encode()).hexdigest(),
        "action_timeout_seconds": seconds,
        "returncode": returncode, "stdout": stdout["text"], "stderr": stderr["text"],
        "stdout_bytes": stdout["bytes"], "stderr_bytes": stderr["bytes"],
        "stdout_truncated": stdout["truncated"], "stderr_truncated": stderr["truncated"],
        "elapsed_seconds": time.monotonic() - began,
        "children": children, "coverage": "explicit_helper_calls_only",
        "helper_observations_are_os_attestation": False,
    }
    if child_preflight:
        record.update({key: payload[key] for key in
                       ("child_preflight_version", "child_preflight_source_sha256")})
    return record


def main():
    if (sys.platform != "linux" or not Path("/.dockerenv").is_file()
            or os.getuid() != 65534):
        raise SystemExit("This runner only executes inside the reviewed nonroot container")
    payload = json.loads(_HARNESS_BOOTSTRAP)
    record = run_action(payload)
    print(PREFIX + payload["nonce"] + ":" + json.dumps(record), flush=True)
    raise SystemExit(record["returncode"])


if __name__ == "__main__":
    main()
