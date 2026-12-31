"""Audit an official Dream-Folding-Bench run directory for complete trajectory integrity.

Supports both `antigravity-skills` (`solo.md`) and `gemini-cli-skills` (`GEMINI.md`).

Verifies for every expected target in a batch (or --targets subset):
  - run.json metadata (setting=closed-book, effort=xhigh/XHIGH, prune_mb unset/None)
  - targets.json mapping (sessions/tNNN -> target_id)
  - sessions/<tNNN>.trace/raw.jsonl (non-empty raw stream-json)
  - sessions/<tNNN>.trace/events.jsonl (non-empty normalized timeline: think/tool/result/end)
  - sessions/<tNNN>.trace/network.log (non-empty gateway model-call log)
  - sessions/<tNNN>.trace/result.json (session completion record)
  - sessions/<tNNN>.private/home/.gemini/{config/agents/solo.md OR GEMINI.md} (confirms Protein-Folding-Skills injection)
  - sessions/<tNNN>/model.pdb (non-empty final submitted structure)
  - units.jsonl official scores (GDT_TS, TM-score, lDDT)
"""
import argparse
import json
from pathlib import Path
import statistics

REPO_ROOT = Path(__file__).resolve().parents[1]


def load_jsonl(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    out = []
    for ln in path.read_text(encoding="utf-8", errors="replace").splitlines():
        ln = ln.strip()
        if not ln:
            continue
        try:
            out.append(json.loads(ln))
        except json.JSONDecodeError:
            pass
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--batch", default="batch50_v1", choices=["batch50_v1", "batch200_v1"])
    ap.add_argument("--run-dir", type=Path, required=True, help="Path to <runs_dir>/<run_name>")
    ap.add_argument("--targets", default=None, help="Optional comma-separated target IDs (e.g. DF1K-B001)")
    args = ap.parse_args()

    set_path = REPO_ROOT / "batches" / args.batch / "agent_inputs/set.json"
    set_obj = json.loads(set_path.read_text(encoding="utf-8"))
    all_targets = [t["target"] for t in set_obj["targets"]]
    if args.targets:
        wanted = [x.strip() for x in args.targets.split(",") if x.strip()]
    else:
        wanted = all_targets

    run_dir = args.run_dir.resolve()
    run_meta = json.loads((run_dir / "run.json").read_text(encoding="utf-8")) if (run_dir / "run.json").is_file() else {}
    targets_map_raw = json.loads((run_dir / "targets.json").read_text(encoding="utf-8")) if (run_dir / "targets.json").is_file() else {}
    tid_to_sdir = {tid: sdir for sdir, tid in targets_map_raw.items()}

    unit_rows = load_jsonl(run_dir / "units.jsonl")
    by_target_unit = {r.get("target"): r for r in unit_rows if r.get("target")}

    meta_warnings = []
    if run_meta.get("setting") != "closed-book":
        meta_warnings.append(f"setting={run_meta.get('setting')!r} (expected 'closed-book')")
    if str(run_meta.get("effort") or "").lower() != "xhigh":
        meta_warnings.append(f"effort={run_meta.get('effort')!r} (expected 'xhigh' or 'XHIGH')")
    if run_meta.get("prune_mb"):
        meta_warnings.append(f"prune_mb={run_meta.get('prune_mb')!r} (trajectories/workspace may have been pruned!)")

    complete_count = 0
    with_model_count = 0
    skill_injected_count = 0
    skill_used_count = 0
    skill_channels = set()
    incomplete = []
    gdt_scores, tm_scores, lddt_scores = [], [], []

    for tid in wanted:
        sdir = tid_to_sdir.get(tid)
        issues = []
        if not sdir:
            issues.append("missing_in_targets_json")
            incomplete.append({"target": tid, "issues": issues})
            continue

        work = run_dir / "sessions" / sdir
        trace = run_dir / "sessions" / f"{sdir}.trace"
        priv = run_dir / "sessions" / f"{sdir}.private"

        raw_p = trace / "raw.jsonl"
        ev_p = trace / "events.jsonl"
        net_p = trace / "network.log"
        res_p = trace / "result.json"
        solo_md = priv / "home/.gemini/config/agents/solo.md"
        gem_md = priv / "home/.gemini/GEMINI.md"
        model_p = work / "model.pdb"

        if not raw_p.is_file() or raw_p.stat().st_size == 0:
            issues.append("missing_or_empty_raw_jsonl")
        if not ev_p.is_file() or ev_p.stat().st_size == 0:
            issues.append("missing_or_empty_events_jsonl")
        if not net_p.is_file() or net_p.stat().st_size == 0:
            issues.append("missing_or_empty_network_log")
        if not res_p.is_file():
            issues.append("missing_result_json")

        injected = False
        if solo_md.is_file() and "Protein-Folding-Skills" in solo_md.read_text(encoding="utf-8", errors="replace"):
            injected = True
            skill_channels.add("antigravity:solo.md")
        elif gem_md.is_file() and "Protein-Folding-Skills" in gem_md.read_text(encoding="utf-8", errors="replace"):
            injected = True
            skill_channels.add("gemini-cli:GEMINI.md")

        if injected:
            skill_injected_count += 1
        else:
            issues.append("missing_skill_file_solo_md_or_gemini_md")

        has_model = model_p.is_file() and model_p.stat().st_size > 0
        if has_model:
            with_model_count += 1

        if any((work / fn).is_file() for fn in ("core.py", "fold.py", "refine.py", "validate.py")):
            skill_used_count += 1

        urow = by_target_unit.get(tid)
        if not urow:
            issues.append("missing_in_units_jsonl")
        else:
            if urow.get("gdt_ts") is not None:
                gdt_scores.append(float(urow["gdt_ts"]))
            if urow.get("tm") is not None:
                tm_scores.append(float(urow["tm"]))
            if urow.get("lddt") is not None:
                lddt_scores.append(float(urow["lddt"]))

        if issues:
            incomplete.append({"target": tid, "session_dir": sdir, "has_model": has_model, "issues": issues})
        else:
            complete_count += 1

    report = {
        "ok": len(incomplete) == 0 and len(meta_warnings) == 0 and complete_count == len(wanted),
        "batch": args.batch,
        "run_dir": str(run_dir),
        "run_meta": {
            "agent": run_meta.get("agent") or run_meta.get("harness"),
            "model": run_meta.get("model"),
            "provider": run_meta.get("provider"),
            "effort": run_meta.get("effort"),
            "setting": run_meta.get("setting"),
            "evaluators": run_meta.get("evaluators"),
            "minutes": run_meta.get("minutes"),
            "isolation": run_meta.get("isolation"),
            "prune_mb": run_meta.get("prune_mb"),
        },
        "meta_warnings": meta_warnings,
        "skill_channels_detected": sorted(skill_channels),
        "counts": {
            "expected_targets": len(wanted),
            "complete_trajectories": complete_count,
            "with_model_pdb": with_model_count,
            "skill_injected": skill_injected_count,
            "skill_modules_written_in_work": skill_used_count,
            "incomplete_count": len(incomplete),
        },
        "scores_mean": {
            "gdt_ts": round(statistics.mean(gdt_scores), 3) if gdt_scores else None,
            "tm": round(statistics.mean(tm_scores), 4) if tm_scores else None,
            "lddt": round(statistics.mean(lddt_scores), 4) if lddt_scores else None,
        },
        "incomplete_targets": incomplete[:20],
    }
    print(json.dumps(report, indent=2, ensure_ascii=True))
    raise SystemExit(0 if report["ok"] else 1)


if __name__ == "__main__":
    main()
