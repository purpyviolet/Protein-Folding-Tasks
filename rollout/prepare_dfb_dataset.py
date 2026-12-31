"""Prepare a verified Dream-Folding-Bench dataset directory and print exact copy-paste commands.

Zero third-party dependencies (Python standard library only).
Guarantees:
  1. Verifies every file hash in batches/<batch>/SHA256SUMS.txt before copying.
  2. Builds <out-dir>/{set.json, references/*.pdb} for official `./dfb --docker`.
  3. Resolves exact absolute paths on THIS machine (no /path/to/... guesswork).
  4. Prints commands with ALL official Dream-Folding-Bench flags passed explicitly so
     nothing depends on host-local defaults or machine.json differences.
"""
import argparse
import hashlib
import json
from pathlib import Path
import shutil

REPO_ROOT = Path(__file__).resolve().parents[1]


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify_batch_sha256(batch_dir: Path) -> int:
    sums_path = batch_dir / "SHA256SUMS.txt"
    if not sums_path.is_file():
        raise RuntimeError(f"Missing {sums_path}")
    lines = [ln.strip() for ln in sums_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    for ln in lines:
        expected, rel = ln.split("  ", 1)
        target = batch_dir / rel
        if not target.is_file():
            raise RuntimeError(f"Missing batch file: {target}")
        actual = sha256_file(target)
        if actual != expected:
            raise RuntimeError(f"SHA-256 mismatch for {rel}: {actual} != {expected}")
    return len(lines)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--batch", default="batch50_v1", choices=["batch50_v1", "batch200_v1"],
        help="Batch to prepare (default: batch50_v1 — run & verify 50 tasks first before batch200_v1)",
    )
    ap.add_argument(
        "--harness", default="antigravity", choices=["antigravity", "gemini-cli"],
        help="Harness with Protein-Folding-Skills: antigravity (agy 1.5.18, container isolation) or gemini-cli (0.71.1, sandbox)",
    )
    ap.add_argument(
        "--out-dir", type=Path, required=True,
        help="Destination dataset directory to pass to `./dfb --docker run -d <out-dir>`",
    )
    ap.add_argument(
        "--runs-dir", type=Path, default=None,
        help="Explicit output directory for `-o <runs-dir>` (default: <out-dir>_runs)",
    )
    ap.add_argument(
        "--provider", default="vertex",
        help="Provider prefix for gemini-4-neon, e.g. vertex, google, or custom DFB_PROVIDERS name such as mr (default: vertex)",
    )
    ap.add_argument(
        "--concurrency", type=int, default=12,
        help="Max concurrent sessions `-n` (default: 12; adjust to physical cores and provider quota, up to 24)",
    )
    args = ap.parse_args()

    batch_dir = REPO_ROOT / "batches" / args.batch
    verified_count = verify_batch_sha256(batch_dir)

    out_dir = args.out_dir.resolve()
    runs_dir = (args.runs_dir.resolve() if args.runs_dir else out_dir.with_name(out_dir.name + "_runs"))
    refs_dst = out_dir / "references"
    refs_dst.mkdir(parents=True, exist_ok=True)
    runs_dir.mkdir(parents=True, exist_ok=True)

    set_src = batch_dir / "agent_inputs/set.json"
    set_dst = out_dir / "set.json"
    shutil.copy2(set_src, set_dst)
    set_obj = json.loads(set_dst.read_text(encoding="utf-8"))
    targets = set_obj["targets"]

    refs_src_dir = batch_dir / "examiner_only/references"
    for t in targets:
        for u in t["units"]:
            rel_ref = Path(u["reference"])
            src_pdb = refs_src_dir / rel_ref.name
            dst_pdb = out_dir / rel_ref
            if not src_pdb.is_file():
                raise RuntimeError(f"Missing reference PDB: {src_pdb}")
            shutil.copy2(src_pdb, dst_pdb)

    if args.harness == "antigravity":
        skill_agent = (REPO_ROOT / "rollout/antigravity-skills/agent.json").resolve()
        effort_flag = "xhigh"
        isolation = "container"
        extra_flags = ""
        build_hint = "docker/build.sh --agents antigravity"
        run_tag = "antigravity_xhigh_skills"
    else:
        skill_agent = (REPO_ROOT / "rollout/gemini-cli-skills/agent.json").resolve()
        effort_flag = "XHIGH"
        isolation = "sandbox"
        extra_flags = "  --max-turns 400 \\\n"
        build_hint = "docker/build.sh"
        run_tag = "gemini_cli_xhigh_skills"

    verify_script = (REPO_ROOT / "rollout/verify_dfb_run.py").resolve()
    first_target = targets[0]["target"]
    model_spec = f"{args.provider}/gemini-4-neon"
    smoke_name = f"{args.batch}_smoke_{first_target}_{args.harness}"
    compare_name = f"{args.batch}_{first_target}_180m_{run_tag}"
    full_name = f"{args.batch}_{run_tag}"

    print(json.dumps({
        "ok": True,
        "batch": args.batch,
        "harness": args.harness,
        "isolation": isolation,
        "effort": effort_flag,
        "verified_sha256_files": verified_count,
        "targets_count": len(targets),
        "first_target": first_target,
        "last_target": targets[-1]["target"],
        "dataset_dir": str(out_dir),
        "runs_dir": str(runs_dir),
        "skill_agent": str(skill_agent),
        "model": model_spec,
        "required_image_build": build_hint,
    }, indent=2, ensure_ascii=True))

    print("\n=== Copy-paste commands (run from your google-research/dream-folding-bench checkout @ 9155eb6b) ===")
    print(f"# Required image build: `{build_hint}`")
    print("# Note: if host `python3 --version` < 3.11, prefix commands with `DFB_PYTHON=/path/to/python3.11+`\n")

    print("# 0) Free pre-flight checks")
    print(f"./dfb --docker doctor --isolation {isolation}")
    print("./dfb --docker providers")
    print(f'./dfb --docker agents "{skill_agent}"')
    print(f'./dfb --docker doctor -a "{skill_agent}" --isolation {isolation}\n')

    print(f"# 1) Zero-cost 1-target pipeline smoke test ({first_target}, 1 min)")
    print(
        f'./dfb --docker run -a baseline-extended -m none '
        f'-d "{out_dir}" -o "{runs_dir}" --name "{args.batch}_baseline_smoke_{isolation}" '
        f'--setting closed-book --isolation {isolation} --targets {first_target} --minutes 1\n'
    )

    print(f"# 2) 1-target real model + Skill test ({first_target}, 180 min full comparison; change --minutes 15 for quick smoke)")
    print(
        f'./dfb --docker run \\\n'
        f'  -a "{skill_agent}" \\\n'
        f'  -m {model_spec} \\\n'
        f'  --effort {effort_flag} \\\n'
        f'  -d "{out_dir}" \\\n'
        f'  -o "{runs_dir}" \\\n'
        f'  --name "{compare_name}" \\\n'
        f'  --setting closed-book \\\n'
        f'  --evaluator geometry,physics \\\n'
        f'  --isolation {isolation} \\\n'
        f'{extra_flags}'
        f'  --rerun paper \\\n'
        f'  -k 1 \\\n'
        f'  --targets {first_target} \\\n'
        f'  --minutes 180\n'
    )
    print(f'# Verify {first_target} trajectory before launching all {len(targets)} tasks:')
    print(f'python3 "{verify_script}" --batch {args.batch} --run-dir "{runs_dir / compare_name}" --targets {first_target}\n')

    print(f"# 3) Full {len(targets)}-task closed-book rollout (ALL official settings explicit; NO --prune-mb)")
    print(
        f'./dfb --docker run \\\n'
        f'  -a "{skill_agent}" \\\n'
        f'  -m {model_spec} \\\n'
        f'  --effort {effort_flag} \\\n'
        f'  -d "{out_dir}" \\\n'
        f'  -o "{runs_dir}" \\\n'
        f'  --name "{full_name}" \\\n'
        f'  --setting closed-book \\\n'
        f'  --evaluator geometry,physics \\\n'
        f'  --isolation {isolation} \\\n'
        f'{extra_flags}'
        f'  --rerun paper \\\n'
        f'  -k 1 \\\n'
        f'  --minutes 180 \\\n'
        f'  -n {args.concurrency} --start-gap 30\n'
    )

    print(f"# 4) Verify all {len(targets)}/{len(targets)} complete trajectories & scores before proceeding to next batch:")
    print(f'python3 "{verify_script}" --batch {args.batch} --run-dir "{runs_dir / full_name}"')


if __name__ == "__main__":
    main()
