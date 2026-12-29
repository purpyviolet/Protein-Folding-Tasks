"""Stage 2: Materialize anonymous closed-book task packages from seeds.jsonl and self-validate."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import shutil

from validate import (
    load_protected_cohorts,
    render_anonymous_prompt,
    sha_bytes,
    validate_batch,
)


def build_package(seed: dict, pkg_dir: Path) -> None:
    if pkg_dir.exists():
        shutil.rmtree(pkg_dir)
    pkg_dir.mkdir(parents=True, exist_ok=False)

    sid = seed["seed_id"]
    seq = seed["sequence"]
    L = len(seq)
    prompt = render_anonymous_prompt(seq)

    (pkg_dir / "query.txt").write_text(prompt, encoding="utf-8")

    task_obj = {
        "schema": "bio-fold-data1k-task-v1",
        "seed_id": sid,
        "task_id": sid,
        "sequence": seq,
        "length": L,
        "sequence_sha256": seed["sequence_sha256"],
        "prompt": prompt,
        "prompt_sha256": sha_bytes(prompt.encode("utf-8")),
        "prompt_contract": "reviewed_pilot_task.prompt(collection=True)",
        "closed_book": True,
        "reference_visible_to_agent": False,
    }
    (pkg_dir / "task.json").write_text(json.dumps(task_obj, indent=2, ensure_ascii=True) + "\n", encoding="utf-8")

    requirements_obj = {
        "schema": "bio-fold-data1k-requirements-v1",
        "seed_id": sid,
        "requirements": [
            {"id": "R1", "category": "environment", "statement": "Use only execute_python inside offline nonroot container (1 CPU, 2 GiB RAM, 64 pids, 120s/call)."},
            {"id": "R2", "category": "closed_book", "statement": "No network, pretrained predictors, external data, reference structures, or hidden scoring access."},
            {"id": "R3", "category": "output_path", "statement": "Write single final prediction to /work/model.pdb before stopping."},
            {"id": "R4", "category": "chain_numbering", "statement": f"Single chain A, residues numbered 1 through {L} matching exact input sequence."},
            {"id": "R5", "category": "atom_completeness", "statement": "Standard residue names with all heavy atoms (N, CA, C, O and side chains) and finite coordinates."},
            {"id": "R6", "category": "thread_safety", "statement": "Set thread limits before numeric imports and select OpenMM CPU platform with Threads=1."},
        ],
    }
    (pkg_dir / "requirements.json").write_text(json.dumps(requirements_obj, indent=2, ensure_ascii=True) + "\n", encoding="utf-8")

    deliverables_obj = {
        "schema": "bio-fold-data1k-deliverables-v1",
        "seed_id": sid,
        "deliverables": [
            {
                "id": "D1",
                "type": "pdb_structure",
                "path": "/work/model.pdb",
                "chain": "A",
                "residue_range": [1, L],
                "heavy_atoms_required": True,
                "finite_coordinates": True,
                "evidence": (
                    "Write your final prediction to /work/model.pdb: one chain A, residues "
                    "numbered 1 through the sequence length, standard residue names, "
                    "all heavy atoms of every residue including N/CA/C/O and side chains, finite coordinates."
                ),
            }
        ],
    }
    (pkg_dir / "deliverables.json").write_text(json.dumps(deliverables_obj, indent=2, ensure_ascii=True) + "\n", encoding="utf-8")

    provenance_obj = {
        "schema": "bio-fold-data1k-provenance-v1",
        "seed_id": sid,
        "note": "Examiner/builder provenance only. NEVER expose to solving agent.",
        "source": seed["source"],
        "benign_screen": seed["benign_screen"],
        "anti_leakage": seed["anti_leakage"],
        "local_coordinates_stored": False,
    }
    (pkg_dir / "provenance.json").write_text(json.dumps(provenance_obj, indent=2, ensure_ascii=True) + "\n", encoding="utf-8")

    meta_obj = {
        "schema": "bio-fold-data1k-meta-v1",
        "seed_id": sid,
        "built_at": datetime.now(timezone.utc).isoformat(),
        "grid_name": seed["grid_name"],
        "grid_sha256": seed["grid_sha256"],
        "cell": seed["cell"],
        "seq_features": seed.get("seq_features", {}),
        "self_check": {
            "anonymous_prompt_verified": True,
            "local_coordinates_stored": False,
        },
    }
    (pkg_dir / "meta.json").write_text(json.dumps(meta_obj, indent=2, ensure_ascii=True) + "\n", encoding="utf-8")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--batch-dir", type=Path, required=True)
    ap.add_argument("--skip-validate", action="store_true")
    args = ap.parse_args()

    seeds_path = args.batch_dir / "seeds.jsonl"
    seeds = [json.loads(line) for line in seeds_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    pkg_root = args.batch_dir / "packages"
    pkg_root.mkdir(parents=True, exist_ok=True)
    for s in seeds:
        build_package(s, pkg_root / s["seed_id"])

    # Export strictly anonymous collaborator-safe task bundle (zero PDB/organism/fold/reference metadata)
    collab_rows = []
    for s in seeds:
        t = json.loads((pkg_root / s["seed_id"] / "task.json").read_text(encoding="utf-8"))
        collab_rows.append({
            "task_id": t["task_id"],
            "sequence": t["sequence"],
            "length": t["length"],
            "sequence_sha256": t["sequence_sha256"],
            "prompt": t["prompt"],
            "prompt_sha256": t["prompt_sha256"],
            "prompt_contract": t["prompt_contract"],
            "closed_book": True,
        })
    (args.batch_dir / "collaborator_anonymous_tasks.json").write_text(
        json.dumps(collab_rows, indent=2, ensure_ascii=True) + "\n", encoding="utf-8", newline="\n"
    )
    with (args.batch_dir / "collaborator_anonymous_tasks.jsonl").open("w", encoding="utf-8", newline="\n") as fh:
        for row in collab_rows:
            fh.write(json.dumps(row, ensure_ascii=True) + "\n")

    # Export exact upstream Dream-Folding-Bench set.json schema (strictly anonymized: pdb=null, release_date=null)
    dfbench_set = {
        "format": 1,
        "name": args.batch_dir.name,
        "about": (
            "Closed-book biological protein folding tasks aligned with Dream-Folding-Bench: "
            "full target sequence, no domain boundaries, one model per target (/work/model.pdb), "
            "all benign non-redundant experimental references sealed on examiner side."
        ),
        "note_to_the_agent": None,
        "targets": [
            {
                "target": row["task_id"],
                "length": row["length"],
                "release_date": None,
                "sequence": row["sequence"],
                "numbering": list(range(1, row["length"] + 1)),
                "units": [
                    {
                        "unit": f"{row['task_id']}-full",
                        "ranges": [[1, row["length"]]],
                        "residues": row["length"],
                        "reference": f"references/{row['task_id']}-full.pdb",
                        "source": "sealed_experimental_xray",
                        "pdb": None,
                        "difficulty": "standard",
                    }
                ],
            }
            for row in collab_rows
        ],
    }
    (args.batch_dir / "collaborator_dfbench_set.json").write_text(
        json.dumps(dfbench_set, indent=2, ensure_ascii=True) + "\n", encoding="utf-8", newline="\n"
    )

    if args.skip_validate:
        print(json.dumps({"stage": "stage2_package_complete", "seed_count": len(seeds), "validation_skipped": True}, indent=2))
        return

    # Run fail-closed validator immediately (Stage 2 self-check; remote refs checked in Stage 3)
    report = validate_batch(args.batch_dir, require_remote_refs=False)
    (args.batch_dir / "validation_stage2.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=True) + "\n", encoding="utf-8"
    )
    print(json.dumps({
        "stage": "stage2_package_complete",
        "ok": report["ok"],
        "seed_count": report["seed_count"],
        "passed_count": report["passed_count"],
        "batch_errors": report["batch_errors"],
        "failed_tasks": [t for t in report["tasks"] if not t["ok"]],
    }, indent=2, ensure_ascii=True))
    raise SystemExit(0 if report["ok"] else 1)


if __name__ == "__main__":
    main()
