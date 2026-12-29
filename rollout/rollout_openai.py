"""OpenAI-compatible closed-book rollout driver for Protein-Folding-Tasks.

Works with any OpenAI-compatible /v1/chat/completions endpoint (vLLM, OpenAI, Gemini
OpenAI-compat, DeepSeek, Kimi, etc.) using ONLY Python standard library + Docker.

Exposes a single tool `execute_python(code)` backed by the pinned Dream-Folding-Bench
offline Docker container (`docker_runner.ContainerSession`).

Outputs:
  <out_dir>/runs/<task_id>/         Full trajectory (messages.jsonl, requests.jsonl,
                                    action_XXX.py, result_XXX.json, candidate_XXX.pdb,
                                    events.jsonl, manifest.json, artifacts/model.pdb,
                                    summary.json)
  <out_dir>/submissions/<task_id>/model.pdb   Ready for examiner_only/grade_batch*.py
  <out_dir>/pending.txt             Tasks with tool_result_unknown or transport gaps (not zeroed)
"""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import sys
import time
import urllib.error
import urllib.request

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from docker_runner import ContainerSession, IMAGE, IMAGE_ID, now_utc, save_json, sha_file

EXECUTE_PYTHON_TOOL = {
    "type": "function",
    "function": {
        "name": "execute_python",
        "description": (
            "Execute Python code inside the persistent offline nonroot container (/work persists across calls; "
            "1 CPU, 2 GiB RAM, 64 pids, 120s timeout; numpy, scipy, OpenMM available; no Bio, no network)."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "code": {
                    "type": "string",
                    "description": "Complete UTF-8 Python script to execute (<= 100,000 bytes).",
                }
            },
            "required": ["code"],
        },
    },
}


def load_tasks(tasks_path: Path, prompt_path: Path | None) -> list[dict]:
    data = json.loads(tasks_path.read_text(encoding="utf-8"))
    # Support both agent_inputs/tasks.json (list) and agent_inputs/set.json (dfbench dict)
    if isinstance(data, list):
        return [
            {
                "task_id": row["task_id"],
                "sequence": row["sequence"],
                "prompt": row["prompt"],
            }
            for row in data
        ]
    if isinstance(data, dict) and "targets" in data:
        if not prompt_path or not prompt_path.is_file():
            raise ValueError("--prompt is required when loading a set.json file")
        tpl = prompt_path.read_text(encoding="utf-8")
        return [
            {
                "task_id": t["target"],
                "sequence": t["sequence"],
                "prompt": tpl.replace("@SEQUENCE@", t["sequence"]),
            }
            for t in data["targets"]
        ]
    raise ValueError(f"Unrecognized task file format: {tasks_path}")


def load_system_prompt(skill_files: list[Path]) -> str | None:
    if not skill_files:
        return None
    parts = [p.read_text(encoding="utf-8").strip() for p in skill_files]
    return "\n\n---\n\n".join(parts)


def chat_completion(
    base_url: str,
    api_key: str,
    payload: dict,
    timeout: int = 300,
    max_retries: int = 4,
) -> tuple[dict | None, dict]:
    url = base_url.rstrip("/") + "/chat/completions"
    raw = json.dumps(payload).encode("utf-8")
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {api_key or 'EMPTY'}",
    }
    last_err = None
    for attempt in range(1, max_retries + 1):
        t0 = time.monotonic()
        try:
            req = urllib.request.Request(url, data=raw, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                body = json.loads(resp.read().decode("utf-8"))
                meta = {
                    "ok": True,
                    "http_status": resp.status,
                    "attempt": attempt,
                    "elapsed_seconds": round(time.monotonic() - t0, 3),
                    "usage": body.get("usage"),
                    "finish_reason": (body.get("choices") or [{}])[0].get("finish_reason"),
                }
                return body, meta
        except urllib.error.HTTPError as exc:
            err_text = exc.read().decode("utf-8", errors="replace")[:500]
            last_err = f"HTTP {exc.code}: {err_text}"
            if exc.code in (400, 401, 403, 404):
                break
        except Exception as exc:
            last_err = f"{type(exc).__name__}: {exc}"
        time.sleep(min(15, 2 ** attempt))
    return None, {"ok": False, "error": last_err}


def run_single_task(
    task: dict,
    *,
    out_dir: Path,
    args,
    system_prompt: str | None,
) -> dict:
    tid = task["task_id"]
    run_dir = out_dir / "runs" / tid
    if run_dir.exists():
        # Never overwrite first attempt
        summary_p = run_dir / "summary.json"
        if summary_p.is_file():
            return json.loads(summary_p.read_text(encoding="utf-8"))
        raise RuntimeError(f"Incomplete existing run directory {run_dir}; move or inspect before retrying")

    session = ContainerSession(
        run_dir,
        task_id=tid,
        sequence=task["sequence"],
        cpu_core=args.core,
        image=args.image,
        expected_image_id=args.image_id,
    )
    session.start()

    messages: list[dict] = []
    if system_prompt:
        messages.append({"role": "system", "content": system_prompt})
    messages.append({"role": "user", "content": task["prompt"]})

    msg_log = (run_dir / "messages.jsonl").open("a", encoding="utf-8")
    req_log = (run_dir / "requests.jsonl").open("a", encoding="utf-8")
    for m in messages:
        msg_log.write(json.dumps({"at": now_utc(), **m}, ensure_ascii=False) + "\n")
    msg_log.flush()

    transport_failed = False
    transport_error = None
    turns = 0
    total_prompt_tokens = 0
    total_completion_tokens = 0
    natural_stop = False

    try:
        while True:
            if args.max_turns and turns >= args.max_turns:
                break
            turns += 1
            payload = {
                "model": args.model,
                "messages": messages,
                "tools": [EXECUTE_PYTHON_TOOL],
                "tool_choice": "auto",
                "max_tokens": args.max_tokens,
            }
            if args.temperature is not None:
                payload["temperature"] = args.temperature
            if args.reasoning_effort:
                payload["reasoning_effort"] = args.reasoning_effort

            body, req_meta = chat_completion(
                args.base_url, args.api_key, payload, timeout=args.http_timeout
            )
            req_log.write(json.dumps({"turn": turns, "at": now_utc(), **req_meta}, ensure_ascii=True) + "\n")
            req_log.flush()

            if body is None:
                transport_failed = True
                transport_error = req_meta.get("error")
                break

            usage = body.get("usage") or {}
            total_prompt_tokens += int(usage.get("prompt_tokens") or 0)
            total_completion_tokens += int(usage.get("completion_tokens") or 0)

            choice = (body.get("choices") or [{}])[0]
            assistant_msg = choice.get("message") or {}
            messages.append(assistant_msg)
            msg_log.write(json.dumps({"turn": turns, "at": now_utc(), **assistant_msg}, ensure_ascii=False) + "\n")
            msg_log.flush()

            tool_calls = assistant_msg.get("tool_calls") or []
            if not tool_calls:
                natural_stop = True
                break

            # Execute tool calls sequentially (per Dream-Folding-Bench contract)
            for tc in tool_calls:
                tc_id = tc.get("id") or f"call_{turns}"
                fn = tc.get("function") or {}
                fname = fn.get("name")
                raw_args = fn.get("arguments") or "{}"
                if fname != "execute_python":
                    tool_out = {"state": "error", "stderr": f"Unknown tool {fname!r}; only execute_python is allowed."}
                else:
                    try:
                        parsed = json.loads(raw_args) if isinstance(raw_args, str) else raw_args
                        code = parsed.get("code", "")
                    except Exception as exc:
                        code = None
                        tool_out = {"state": "error", "stderr": f"Invalid JSON arguments: {exc}"}
                    if code is not None:
                        tool_out = session.execute_python(code)

                tool_msg = {
                    "role": "tool",
                    "tool_call_id": tc_id,
                    "content": json.dumps(tool_out, ensure_ascii=False),
                }
                messages.append(tool_msg)
                msg_log.write(json.dumps({"turn": turns, "at": now_utc(), **tool_msg}, ensure_ascii=False) + "\n")
                msg_log.flush()
    finally:
        msg_log.close()
        req_log.close()
        finish_receipt = session.finish()

    pending_reasons = []
    if transport_failed:
        pending_reasons.append(f"transport_error:{transport_error}")
    if finish_receipt.get("unknown_actions", 0) > 0:
        pending_reasons.append(f"tool_result_unknown:{finish_receipt['unknown_actions']}")
    if finish_receipt.get("collection_returncode") != 0 or finish_receipt.get("stop_returncode") != 0:
        pending_reasons.append("container_collection_or_stop_failed")

    status = "pending" if pending_reasons else ("completed" if finish_receipt.get("has_model_pdb") else "missing_submission")

    # Copy sealed final model.pdb to submissions/<task_id>/model.pdb for examiner_only/grade_batch*.py
    if status == "completed":
        src_pdb = run_dir / "artifacts/model.pdb"
        dst_dir = out_dir / "submissions" / tid
        dst_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src_pdb, dst_dir / "model.pdb")
    elif status == "pending":
        with (out_dir / "pending.txt").open("a", encoding="utf-8") as fh:
            fh.write(tid + "\n")

    summary = {
        "schema": "pft-rollout-summary-v1",
        "task_id": tid,
        "length": len(task["sequence"]),
        "model": args.model,
        "reasoning_effort": args.reasoning_effort,
        "skill_files": [str(p) for p in args.skill_file],
        "status": status,
        "pending_reasons": pending_reasons,
        "natural_stop": natural_stop,
        "turns": turns,
        "prompt_tokens": total_prompt_tokens,
        "completion_tokens": total_completion_tokens,
        "finish": finish_receipt,
        "finished_at": now_utc(),
    }
    save_json(run_dir / "summary.json", summary)
    return summary


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--tasks", type=Path, required=True, help="Path to agent_inputs/tasks.json or agent_inputs/set.json")
    ap.add_argument("--prompt", type=Path, default=None, help="Path to agent_inputs/prompt.txt (required for set.json)")
    ap.add_argument("--out-dir", type=Path, required=True, help="Output directory for runs/, submissions/, pending.txt")
    ap.add_argument("--base-url", required=True, help="OpenAI-compatible base URL (e.g. http://127.0.0.1:8000/v1)")
    ap.add_argument("--api-key", default=os.environ.get("OPENAI_API_KEY", "EMPTY"))
    ap.add_argument("--model", required=True, help="Model name served by endpoint")
    ap.add_argument("--core", type=int, required=True, help="Dedicated host CPU core ID for --cpuset-cpus")
    ap.add_argument("--shard", default="0/1", help="Shard spec K/N (0-indexed), e.g. 0/4")
    ap.add_argument("--skill-file", type=Path, action="append", default=[], help="Optional SKILL.md to inject as system prompt")
    ap.add_argument("--reasoning-effort", default=None)
    ap.add_argument("--max-tokens", type=int, default=16384)
    ap.add_argument("--temperature", type=float, default=None)
    ap.add_argument("--max-turns", type=int, default=0, help="0 = unlimited until natural stop (benchmark default)")
    ap.add_argument("--http-timeout", type=int, default=300)
    ap.add_argument("--image", default=IMAGE, help=f"Official Dream-Folding-Bench session image (default: {IMAGE})")
    ap.add_argument("--image-id", default=IMAGE_ID, help="Optional local Docker image sha256 pin")
    args = ap.parse_args()

    shard_idx, shard_total = (int(x) for x in args.shard.split("/"))
    if not (0 <= shard_idx < shard_total):
        raise ValueError(f"Invalid shard {args.shard!r}")

    all_tasks = load_tasks(args.tasks, args.prompt)
    my_tasks = [t for i, t in enumerate(all_tasks) if i % shard_total == shard_idx]
    system_prompt = load_system_prompt(args.skill_file)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    (args.out_dir / "submissions").mkdir(exist_ok=True)

    print(json.dumps({
        "stage": "rollout_start",
        "shard": args.shard,
        "assigned_tasks": len(my_tasks),
        "core": args.core,
        "model": args.model,
        "skill_count": len(args.skill_file),
    }), flush=True)

    for t in my_tasks:
        res = run_single_task(t, out_dir=args.out_dir, args=args, system_prompt=system_prompt)
        print(json.dumps({
            "task_id": res["task_id"],
            "status": res["status"],
            "turns": res["turns"],
            "actions": (res.get("finish") or {}).get("total_actions"),
            "has_model_pdb": (res.get("finish") or {}).get("has_model_pdb"),
        }), flush=True)


if __name__ == "__main__":
    main()
