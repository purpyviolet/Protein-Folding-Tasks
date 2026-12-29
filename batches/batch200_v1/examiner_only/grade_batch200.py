"""Standalone Dream-Folding-Bench examiner scorer for bio_fold_data1k_batch200_20261229_001.

Examiner-side ONLY. Keep examiner_only/ strictly outside any agent workspace.

Usage:
  1) Build TMscore once on Linux (requires g++):
       bash examiner_only/upstream_scorer/dfbench/scoring/build.sh
  2) Self-check all 200 sealed references (must reach 100.0 / 1.0 / 1.0):
       python examiner_only/grade_batch200.py --self-check
  3) Grade model submissions (<submissions_dir>/<task_id>/model.pdb or <task_id>.pdb):
       python examiner_only/grade_batch200.py --submissions-dir /path/to/preds --out-dir /path/to/grading_out
"""
import argparse
import csv
from datetime import datetime, timezone
import hashlib
import importlib
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
UPSTREAM_ROOT = HERE / "upstream_scorer"
REFERENCES_DIR = HERE / "references"
MANIFEST_PATH = HERE / "references_manifest.json"

PINNED_SCORER_COMMIT = "9155eb6b33553d38b9bc377331c68e477ec54b61"
PINNED_FILES = {
    "dfbench/scoring/score.py": "edf454ba6e037624ffc93c29aa0770f3fc96efb8e58db9f9f72a722743c48aea",
    "dfbench/scoring/pdbio.py": "e0c85c54973258cd3efb047186b63f6ed4a8934648af185f46605b80ff69f2ab",
}
MAX_SUBMISSION_BYTES = 2_000_000


def sha_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_pinned_scorer():
    for rel, expected in PINNED_FILES.items():
        p = UPSTREAM_ROOT / rel
        if not p.is_file() or sha_file(p) != expected:
            raise RuntimeError(f"Pinned upstream scorer file mismatch or missing: {rel}")
    tmscore_bin = UPSTREAM_ROOT / "dfbench/scoring/bin/TMscore"
    if not tmscore_bin.is_file():
        raise RuntimeError(
            "TMscore binary not built yet. Run:\n"
            f"  bash {UPSTREAM_ROOT / 'dfbench/scoring/build.sh'}"
        )
    sys.path.insert(0, str(UPSTREAM_ROOT))
    sys.path.insert(0, str(HERE))
    score_mod = importlib.import_module("dfbench.scoring.score")
    val_mod = importlib.import_module("validate_pilot_pdb")
    return score_mod, val_mod, sha_file(tmscore_bin)


def load_and_verify_manifest() -> dict:
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    for item in manifest["targets"]:
        ref_path = REFERENCES_DIR / item["reference_file"]
        if not ref_path.is_file():
            raise RuntimeError(f"Missing reference file: {ref_path}")
        actual = sha_file(ref_path)
        if actual != item["reference_sha256"]:
            raise RuntimeError(
                f"Reference SHA-256 mismatch for {item['task_id']}: {actual} != {item['reference_sha256']}"
            )
    return manifest


def run_self_check(manifest: dict, score_mod, val_mod, tmscore_sha: str) -> dict:
    rows = []
    failed = []
    for item in manifest["targets"]:
        tid = item["task_id"]
        seq = item["sequence"]
        L = item["length"]
        ref_path = REFERENCES_DIR / item["reference_file"]
        vrep = val_mod.validate(ref_path, seq)
        metrics = score_mod.evaluate(str(ref_path), str(ref_path), ranges=item["ranges"])
        ok = (
            vrep.get("valid_submission") is True
            and vrep.get("limited_bond_geometry_ok") is True
            and "error" not in metrics
            and metrics.get("GDT_TS") == 100.0
            and metrics.get("TM_score") == 1.0
            and metrics.get("lDDT") == 1.0
            and metrics.get("lDDT_CA") == 1.0
            and metrics.get("n_ref_residues") == L
        )
        row = {
            "task_id": tid,
            "length": L,
            "valid_submission": vrep.get("valid_submission"),
            "limited_bond_geometry_ok": vrep.get("limited_bond_geometry_ok"),
            "GDT_TS": metrics.get("GDT_TS"),
            "TM_score": metrics.get("TM_score"),
            "lDDT": metrics.get("lDDT"),
            "lDDT_CA": metrics.get("lDDT_CA"),
            "ok": ok,
        }
        rows.append(row)
        if not ok:
            failed.append(row)
    return {
        "schema": "bio-fold-data1k-collab-selfcheck-v1",
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "scorer_commit": PINNED_SCORER_COMMIT,
        "tmscore_binary_sha256": tmscore_sha,
        "total": len(rows),
        "passed": len(rows) - len(failed),
        "ok": len(failed) == 0 and len(rows) > 0,
        "failed": failed,
    }


def load_pending_set(path: Path | None) -> set[str]:
    if not path:
        return set()
    raw = path.read_text(encoding="utf-8").strip()
    if not raw:
        return set()
    if path.suffix.lower() == ".json":
        obj = json.loads(raw)
        if isinstance(obj, list):
            return {str(x) for x in obj}
        if isinstance(obj, dict):
            return {str(k) for k in obj.keys()}
    return {line.strip() for line in raw.splitlines() if line.strip() and not line.strip().startswith("#")}


def locate_submission(sub_dir: Path, task_id: str) -> Path | None:
    p1 = sub_dir / task_id / "model.pdb"
    if p1.is_file():
        return p1
    p2 = sub_dir / f"{task_id}.pdb"
    if p2.is_file():
        return p2
    return None


def grade_submissions(
    manifest: dict, sub_dir: Path, out_dir: Path, pending_ids: set[str],
    score_mod, val_mod, tmscore_sha: str,
) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    rows = []
    for item in manifest["targets"]:
        tid = item["task_id"]
        seq = item["sequence"]
        L = item["length"]
        ref_path = REFERENCES_DIR / item["reference_file"]

        if tid in pending_ids:
            rows.append({
                "task_id": tid, "length": L, "status": "pending",
                "submission_path": None, "submission_sha256": None,
                "valid_submission": None, "basic_gate": None, "extended_geometry_screen_pass": None,
                "GDT_TS": None, "TM_score": None, "GDT_HA": None, "lDDT": None, "lDDT_CA": None,
                "error": None,
            })
            continue

        model_path = locate_submission(sub_dir, tid)
        if model_path is None:
            # Benchmark rule: sealed missing submission scores 0.0 in denominator (pending gaps stay pending)
            rows.append({
                "task_id": tid, "length": L, "status": "missing_submission",
                "submission_path": None, "submission_sha256": None,
                "valid_submission": False, "basic_gate": False, "extended_geometry_screen_pass": False,
                "GDT_TS": 0.0, "TM_score": 0.0, "GDT_HA": 0.0, "lDDT": 0.0, "lDDT_CA": 0.0,
                "error": None,
            })
            continue

        if model_path.stat().st_size > MAX_SUBMISSION_BYTES:
            raise ValueError(f"Submission exceeds {MAX_SUBMISSION_BYTES} bytes: {model_path}")
        sub_sha = sha_file(model_path)
        vrep = val_mod.validate(model_path, seq)
        metrics = score_mod.evaluate(str(model_path), str(ref_path), ranges=item["ranges"])
        rows.append({
            "task_id": tid,
            "length": L,
            "status": "scored",
            "submission_path": str(model_path.relative_to(sub_dir).as_posix()),
            "submission_sha256": sub_sha,
            "valid_submission": bool(vrep.get("valid_submission")),
            "basic_gate": bool(vrep.get("preregistered_basic_physical_gate")),
            "extended_geometry_screen_pass": bool(vrep.get("extended_geometry_screen_pass")),
            "GDT_TS": float(metrics.get("GDT_TS", 0.0)),
            "TM_score": float(metrics.get("TM_score", 0.0)),
            "GDT_HA": float(metrics.get("GDT_HA", 0.0)),
            "lDDT": float(metrics.get("lDDT", 0.0)),
            "lDDT_CA": float(metrics.get("lDDT_CA", 0.0)),
            "error": metrics.get("error"),
        })

    def mean_metrics(subset):
        if not subset:
            return None
        return {
            k: round(sum(r[k] for r in subset) / len(subset), 4)
            for k in ("GDT_TS", "TM_score", "GDT_HA", "lDDT", "lDDT_CA")
        }

    settled = [r for r in rows if r["status"] in ("scored", "missing_submission")]
    valid_only = [r for r in rows if r["status"] == "scored" and r["valid_submission"]]
    pending_rows = [r for r in rows if r["status"] == "pending"]
    missing_rows = [r for r in rows if r["status"] == "missing_submission"]
    ext_pass = [r for r in rows if r["extended_geometry_screen_pass"] is True]

    summary = {
        "schema": "bio-fold-data1k-collab-grading-v1",
        "graded_at": datetime.now(timezone.utc).isoformat(),
        "batch": manifest["batch"],
        "scorer_commit": PINNED_SCORER_COMMIT,
        "tmscore_binary_sha256": tmscore_sha,
        "counts": {
            "total_tasks": len(rows),
            "settled_in_denominator": len(settled),
            "scored_with_submission": sum(1 for r in rows if r["status"] == "scored"),
            "valid_submissions": len(valid_only),
            "extended_geometry_screen_pass": len(ext_pass),
            "missing_submissions_zero": len(missing_rows),
            "pending_excluded_not_zero": len(pending_rows),
        },
        "settled_mean_metrics": mean_metrics(settled),
        "valid_only_diagnostic_metrics": mean_metrics(valid_only),
        "rows": rows,
    }
    (out_dir / "grading_summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=True) + "\n", encoding="utf-8"
    )
    csv_cols = [
        "task_id", "length", "status", "valid_submission", "basic_gate",
        "extended_geometry_screen_pass", "GDT_TS", "TM_score", "GDT_HA",
        "lDDT", "lDDT_CA", "submission_sha256", "error",
    ]
    with (out_dir / "grading_table.csv").open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=csv_cols)
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k) for k in csv_cols})
    return summary


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--self-check", action="store_true", help="Verify all 200 references score 100/1.0/1.0")
    ap.add_argument("--submissions-dir", type=Path, default=None, help="Directory with <task_id>/model.pdb")
    ap.add_argument("--out-dir", type=Path, default=None, help="Output directory for grading_summary.json & CSV")
    ap.add_argument("--pending-list", type=Path, default=None, help="Optional list of pending task IDs (not zeroed)")
    args = ap.parse_args()

    score_mod, val_mod, tmscore_sha = load_pinned_scorer()
    manifest = load_and_verify_manifest()

    if args.self_check:
        rep = run_self_check(manifest, score_mod, val_mod, tmscore_sha)
        print(json.dumps(rep, indent=2, ensure_ascii=True))
        raise SystemExit(0 if rep["ok"] else 1)

    if not args.submissions_dir or not args.out_dir:
        raise SystemExit("Provide --self-check OR both --submissions-dir and --out-dir")

    pending_ids = load_pending_set(args.pending_list)
    summary = grade_submissions(manifest, args.submissions_dir, args.out_dir, pending_ids, score_mod, val_mod, tmscore_sha)
    print(json.dumps({
        "batch": summary["batch"],
        "counts": summary["counts"],
        "settled_mean_metrics": summary["settled_mean_metrics"],
        "valid_only_diagnostic_metrics": summary["valid_only_diagnostic_metrics"],
    }, indent=2, ensure_ascii=True))


if __name__ == "__main__":
    main()
