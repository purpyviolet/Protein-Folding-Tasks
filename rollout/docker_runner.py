"""Dream-Folding-Bench compliant offline Docker container session runner.

Reproduces the restricted offline container environment and child-supervision protocol
on top of the official Dream-Folding-Bench session image built via `docker/build.sh`:
  - Default image: dream-folding-bench-session:1.0.0 (override via --image or DFB_SESSION_IMAGE)
  - --network none, --read-only, --cap-drop ALL, --security-opt no-new-privileges:true
  - --user 65534:65534, --memory 2g --memory-swap 2g, --pids-limit 64
  - --cpus 1 --cpuset-cpus <core>, tmpfs /tmp (128m) and /work (128m)
  - Auto-detects official /opt/dfb/session-python/bin/python + /opt/dfb/evaluators/openmm
  - Sequential execute_python calls, 120s timeout, <= 100 KB code, harness_run_python helper
  - Per-step /work/model.pdb snapshots, events.jsonl, and sealed /work artifact collection
"""
import argparse
from datetime import datetime, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import tarfile
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from harness_child_protocol import VERSION as CHILD_SUPERVISION_VERSION, build, parse

IMAGE = os.environ.get("DFB_SESSION_IMAGE", "dream-folding-bench-session:1.0.0")
IMAGE_ID: str | None = None
OFFICIAL_PYTHON = "/opt/dfb/session-python/bin/python"
OFFICIAL_OPENMM = "/opt/dfb/evaluators/openmm"
ACTION_SECONDS = 120
MAX_CODE_BYTES = 100_000
MAX_MODEL_BYTES = 2_000_000
MAX_ARTIFACTS_BYTES = 128 * 1024 * 1024


def now_utc() -> str:
    return datetime.now(timezone.utc).isoformat()


def sha_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha_file(path: Path) -> str:
    return sha_bytes(path.read_bytes())


def save_json(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(value, indent=2, ensure_ascii=True) + "\n", encoding="utf-8")
    tmp.replace(path)


def parse_cpuset(cpuset: str) -> set[int]:
    assigned = set()
    for part in cpuset.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            lo, hi = part.split("-", 1)
            assigned.update(range(int(lo), int(hi) + 1))
        else:
            assigned.add(int(part))
    return assigned


def assigned_container_cores() -> set[int]:
    ids = subprocess.check_output(["docker", "ps", "-q"], text=True, timeout=20).split()
    if not ids:
        return set()
    items = json.loads(subprocess.check_output(["docker", "inspect", *ids], text=True, timeout=20))
    cores = set()
    for item in items:
        cores |= parse_cpuset(item.get("HostConfig", {}).get("CpusetCpus", ""))
    return cores


def verify_docker_image(image: str = IMAGE, expected_id: str | None = IMAGE_ID) -> dict:
    raw = subprocess.check_output(["docker", "image", "inspect", image], text=True, timeout=20)
    info = json.loads(raw)[0]
    if expected_id and info["Id"] != expected_id:
        raise RuntimeError(f"Docker image ID mismatch for {image}: {info['Id']} != {expected_id}")
    return info


class ContainerSession:
    """Manages one isolated Dream-Folding-Bench container for a single task attempt."""

    def __init__(
        self,
        run_dir: Path,
        *,
        task_id: str,
        sequence: str,
        cpu_core: int,
        image: str = IMAGE,
        expected_image_id: str | None = IMAGE_ID,
        action_seconds: int = ACTION_SECONDS,
        container_prefix: str = "pft-",
    ):
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", task_id):
            raise ValueError(f"Invalid task_id: {task_id!r}")
        self.run_dir = Path(run_dir).resolve()
        self.task_id = task_id
        self.sequence = sequence
        self.cpu_core = int(cpu_core)
        self.image = image
        self.expected_image_id = expected_image_id
        self.action_seconds = int(action_seconds)
        self.container_name = f"{container_prefix}{task_id}_{secrets.token_hex(4)}"
        self.action_index = 0
        self.unknown_count = 0
        self.python_bin = "python3"
        self.pythonpath: str | None = None
        self.started = False
        self.finished = False

    def _append_event(self, event: dict) -> None:
        with (self.run_dir / "events.jsonl").open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(event, ensure_ascii=True) + "\n")
            fh.flush()

    def start(self) -> dict:
        if self.started:
            raise RuntimeError("ContainerSession already started")
        if self.cpu_core in assigned_container_cores():
            raise RuntimeError(f"CPU core {self.cpu_core} is already assigned to another running Docker container")
        img = verify_docker_image(self.image, self.expected_image_id)
        self.run_dir.mkdir(parents=True, exist_ok=False)

        spec = {
            "schema": "pft-container-session-v1",
            "task_id": self.task_id,
            "sequence": self.sequence,
            "sequence_sha256": sha_bytes(self.sequence.encode("ascii")),
            "length": len(self.sequence),
            "started_at": now_utc(),
            "image": self.image,
            "image_id": img["Id"],
            "container_name": self.container_name,
            "cpu_core": self.cpu_core,
            "action_timeout_seconds": self.action_seconds,
            "child_supervision_version": CHILD_SUPERVISION_VERSION,
            "reference_visible_to_agent": False,
        }
        save_json(self.run_dir / "task.json", spec)

        docker_cmd = [
            "docker", "run", "-d", "--name", self.container_name,
            "--entrypoint", "",
            "--network", "none", "--read-only", "--cap-drop", "ALL",
            "--security-opt", "no-new-privileges:true", "--user", "65534:65534",
            "--memory", "2g", "--memory-swap", "2g", "--pids-limit", "64",
            "--cpus", "1", "--cpuset-cpus", str(self.cpu_core),
            "-e", "PYTHONDONTWRITEBYTECODE=1", "-e", "HOME=/tmp", "-e", "TMPDIR=/tmp",
            "--tmpfs", "/tmp:rw,noexec,nosuid,nodev,size=128m,mode=1777",
            "--tmpfs", "/work:rw,noexec,nosuid,nodev,size=128m,mode=1777",
            self.image, "sleep", "infinity",
        ]
        res = subprocess.run(docker_cmd, text=True, capture_output=True, timeout=30)
        self._append_event({
            "type": "container_start", "at": now_utc(),
            "command": docker_cmd, "returncode": res.returncode,
            "stdout": res.stdout, "stderr": res.stderr,
        })
        if res.returncode != 0:
            raise RuntimeError(f"docker run failed: {res.stderr}")
        self.started = True

        # Auto-detect official Dream-Folding-Bench session Python & OpenMM path
        probe = subprocess.run(
            [
                "docker", "exec", self.container_name, "sh", "-c",
                f"if [ -x {OFFICIAL_PYTHON} ]; then echo {OFFICIAL_PYTHON}; "
                "elif command -v python3 >/dev/null 2>&1; then command -v python3; "
                "else command -v python; fi; "
                f"if [ -d {OFFICIAL_OPENMM} ]; then echo {OFFICIAL_OPENMM}; fi",
            ],
            text=True, capture_output=True, timeout=15,
        )
        lines = [ln.strip() for ln in (probe.stdout or "").splitlines() if ln.strip()]
        if lines:
            self.python_bin = lines[0]
        if len(lines) > 1:
            self.pythonpath = lines[1]
        spec["python_bin"] = self.python_bin
        spec["pythonpath"] = self.pythonpath
        save_json(self.run_dir / "task.json", spec)
        return spec

    def execute_python(self, code: str) -> dict:
        if not self.started or self.finished:
            raise RuntimeError("ContainerSession is not running")
        if not isinstance(code, str):
            return {"state": "error", "returncode": 1, "stdout": "", "stderr": "code must be a string"}
        raw = code.encode("utf-8")
        if not 0 < len(raw) <= MAX_CODE_BYTES:
            return {
                "state": "error", "returncode": 1, "stdout": "",
                "stderr": f"code must be 1..{MAX_CODE_BYTES} UTF-8 bytes (got {len(raw)})",
            }

        self.action_index += 1
        idx = self.action_index
        tag = f"action_{idx:03d}"
        code_sha = sha_bytes(raw)
        (self.run_dir / f"{tag}.py").write_text(code, encoding="utf-8")
        self._append_event({
            "type": "tool_call", "at": now_utc(), "index": idx,
            "tool": "execute_python", "code_sha256": code_sha,
        })

        source, identity = build(code, self.action_seconds, tag)
        save_json(self.run_dir / f"child_identity_{idx:03d}.json", identity)
        obs_path = self.run_dir / f"child_observation_{idx:03d}.json"
        began = time.monotonic()

        exec_cmd = ["docker", "exec", "-i", "-w", "/work"]
        if self.pythonpath:
            exec_cmd.extend(["-e", f"PYTHONPATH={self.pythonpath}"])
        exec_cmd.extend([
            self.container_name,
            "timeout", "-k", "2", str(self.action_seconds), self.python_bin, "-u", "-",
        ])
        try:
            res = subprocess.run(
                exec_cmd,
                input=source, text=True, capture_output=True,
                timeout=self.action_seconds + 8,
            )
            save_json(obs_path, {
                "identity": identity, "command_returncode": res.returncode,
                "stdout": res.stdout, "stderr": res.stderr,
                "wrapper_source_sha256": sha_bytes(source.encode("utf-8")),
            })
            try:
                observed = parse(res.stdout, res.returncode, identity)
            except ValueError as exc:
                self.unknown_count += 1
                self._append_event({
                    "type": "tool_result_unknown", "at": now_utc(), "index": idx,
                    "reason": str(exc), "observation_path": obs_path.name,
                })
                return {
                    "state": "unknown", "index": idx, "returncode": None,
                    "stdout": "", "stderr": f"tool_result_unknown: {exc}",
                    "elapsed_seconds": round(time.monotonic() - began, 3),
                }

            observed["child_supervision"].update(
                observation_path=obs_path.name,
                observation_sha256=sha_file(obs_path),
                runner_stderr=res.stderr,
            )
            event = {
                "type": "tool_result", "at": now_utc(), "index": idx,
                "returncode": res.returncode,
                "stdout": observed["stdout"],
                "stderr": observed["stderr"],
                "elapsed_seconds": round(time.monotonic() - began, 3),
                "child_supervision": observed["child_supervision"],
            }
        except subprocess.TimeoutExpired as exc:
            self.unknown_count += 1
            subprocess.run(["docker", "stop", "-t", "1", self.container_name], capture_output=True, timeout=10)
            out_s = exc.stdout.decode(errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
            err_s = exc.stderr.decode(errors="replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
            save_json(obs_path, {
                "identity": identity, "command_returncode": None,
                "outer_observation_timeout": True, "stdout": out_s, "stderr": err_s,
            })
            self._append_event({
                "type": "tool_result_unknown", "at": now_utc(), "index": idx,
                "reason": "Outer observer timed out; container stopped",
                "observation_path": obs_path.name,
            })
            return {
                "state": "unknown", "index": idx, "returncode": None,
                "stdout": "", "stderr": "tool_result_unknown: outer observer timed out",
                "elapsed_seconds": round(time.monotonic() - began, 3),
            }

        self._append_event(event)
        save_json(self.run_dir / f"result_{idx:03d}.json", event)

        # Snapshot /work/model.pdb if present
        candidate_sha = None
        snap = subprocess.run(
            [
                "docker", "exec", self.container_name, "sh", "-c",
                f"test -f /work/model.pdb && test $(wc -c < /work/model.pdb) -le {MAX_MODEL_BYTES} && cat /work/model.pdb",
            ],
            capture_output=True, timeout=15,
        )
        if snap.returncode == 0 and snap.stdout:
            cand = self.run_dir / f"candidate_{idx:03d}.pdb"
            cand.write_bytes(snap.stdout)
            candidate_sha = sha_bytes(snap.stdout)
            self._append_event({
                "type": "candidate_snapshot", "at": now_utc(), "index": idx,
                "path": cand.name, "sha256": candidate_sha,
            })

        cs = {k: v for k, v in event["child_supervision"].items() if k != "observation_path"}
        return {
            "state": "completed",
            "index": idx,
            "returncode": event["returncode"],
            "stdout": event["stdout"],
            "stderr": event["stderr"],
            "elapsed_seconds": event["elapsed_seconds"],
            "child_supervision": cs,
            "candidate_sha256": candidate_sha,
        }

    def finish(self) -> dict:
        if not self.started or self.finished:
            return {"state": "already_finished"}
        dest = self.run_dir / "artifacts"
        dest.mkdir(exist_ok=True)
        res = subprocess.run(
            ["docker", "exec", self.container_name, "tar", "-C", "/work", "-cf", "-", "."],
            capture_output=True, timeout=60,
        )
        total_bytes = 0
        if res.returncode == 0:
            with tarfile.open(fileobj=io.BytesIO(res.stdout), mode="r:") as archive:
                for member in archive:
                    rel = Path(member.name)
                    if rel.is_absolute() or ".." in rel.parts or member.islnk() or member.issym():
                        raise ValueError(f"Unsafe artifact member: {member.name}")
                    if member.isdir() or not member.isfile():
                        continue
                    total_bytes += member.size
                    if total_bytes > MAX_ARTIFACTS_BYTES:
                        raise ValueError("Artifact collection exceeds 128 MiB limit")
                    out_path = (dest / rel).resolve()
                    if not out_path.is_relative_to(dest.resolve()):
                        raise ValueError(f"Artifact escaped destination: {member.name}")
                    out_path.parent.mkdir(parents=True, exist_ok=True)
                    with archive.extractfile(member) as src:
                        out_path.write_bytes(src.read())

        insp = subprocess.run(["docker", "inspect", self.container_name], text=True, capture_output=True, timeout=15)
        (self.run_dir / "container_inspect.json").write_text(insp.stdout, encoding="utf-8")

        manifest = []
        for p in sorted(dest.rglob("*")):
            if p.is_file() and not p.is_symlink():
                manifest.append({
                    "path": p.relative_to(dest).as_posix(),
                    "bytes": p.stat().st_size,
                    "sha256": sha_file(p),
                })
        save_json(self.run_dir / "manifest.json", manifest)
        self._append_event({
            "type": "collection", "at": now_utc(),
            "returncode": res.returncode, "files": manifest,
            "stderr": res.stderr.decode(errors="replace"),
        })

        stop = subprocess.run(["docker", "rm", "-f", self.container_name], text=True, capture_output=True, timeout=25)
        self._append_event({
            "type": "container_stop", "at": now_utc(),
            "returncode": stop.returncode, "stdout": stop.stdout, "stderr": stop.stderr,
        })
        self.finished = True

        receipt = {
            "state": "finished",
            "task_id": self.task_id,
            "total_actions": self.action_index,
            "unknown_actions": self.unknown_count,
            "collection_returncode": res.returncode,
            "stop_returncode": stop.returncode,
            "artifact_count": len(manifest),
            "has_model_pdb": any(m["path"] == "model.pdb" for m in manifest),
            "model_pdb_sha256": next((m["sha256"] for m in manifest if m["path"] == "model.pdb"), None),
            "manifest_sha256": sha_file(self.run_dir / "manifest.json"),
        }
        save_json(self.run_dir / "finish_receipt.json", receipt)
        return receipt


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Inspect official Dream-Folding-Bench Docker session image.")
    ap.add_argument("--image", default=IMAGE, help=f"Official Dream-Folding-Bench session image (default: {IMAGE})")
    ap.add_argument("--image-id", default=IMAGE_ID, help="Optional local Docker image sha256 pin")
    a = ap.parse_args()
    info = verify_docker_image(a.image, a.image_id)
    print(json.dumps({"ok": True, "image": a.image, "id": info["Id"]}, indent=2))
