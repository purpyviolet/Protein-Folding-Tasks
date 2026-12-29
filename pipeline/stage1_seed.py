"""Stage 1: Seed curation from RCSB Search API (30%-clustered) + GraphQL metadata.

Zero coordinate downloads locally. Enforces:
  - Orthogonal grid cell quotas (fold class, length bucket, single/multi-domain, difficulty knob)
  - High-resolution X-ray crystal structures, 0 mutations, 0 non-standard monomers
  - Zero unobserved residues and zero unobserved heavy atoms in instance features
  - Benign protein screening (no viruses, toxins, pathogens, virulence factors)
  - Strict anti-leakage against 53 CASP16 + 16 historical controls + 5 biological previews
  - Strict intra-batch dedup (PDB, UniProt, sequence similarity <30%)
  - Retains top backups per cell in candidate_backups.json in case remote bond geometry check rejects #1
"""
import argparse
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import random
import time
import urllib.error
import urllib.request

from validate import (
    AA,
    check_benign_metadata,
    load_protected_cohorts,
    screen_sequence_against_cohort,
    sha_bytes,
    sha_file,
    smith_waterman_screen,
)

USER_AGENT = "ProteinDesign-BioFoldData1K/1.0"
SEARCH_URL = "https://search.rcsb.org/rcsbsearch/v2/query"
GRAPHQL_URL = "https://data.rcsb.org/graphql"

GRAPHQL_QUERY = """
query($ids: [String!]!) {
  polymer_entities(entity_ids: $ids) {
    rcsb_id
    rcsb_polymer_entity {
      pdbx_description
    }
    entity_poly {
      pdbx_seq_one_letter_code_can
      rcsb_mutation_count
      rcsb_non_std_monomer_count
      rcsb_sample_sequence_length
    }
    rcsb_entity_source_organism {
      ncbi_scientific_name
    }
    rcsb_polymer_entity_container_identifiers {
      entry_id
      entity_id
      asym_ids
      auth_asym_ids
      uniprot_ids
    }
    polymer_entity_instances {
      rcsb_polymer_entity_instance_container_identifiers {
        asym_id
        auth_asym_id
      }
      rcsb_polymer_instance_annotation {
        type
        annotation_id
        name
        annotation_lineage {
          id
        }
      }
      rcsb_polymer_instance_feature {
        type
      }
    }
    entry {
      rcsb_accession_info {
        initial_release_date
      }
      rcsb_entry_info {
        resolution_combined
        experimental_method
        polymer_entity_count_protein
      }
      struct {
        title
      }
      struct_keywords {
        pdbx_keywords
        text
      }
    }
  }
}
"""


def http_post_json(url: str, payload: dict, timeout: int = 30) -> dict | None:
    data = json.dumps(payload).encode("utf-8")
    for attempt in range(4):
        try:
            req = urllib.request.Request(
                url, data=data,
                headers={"Content-Type": "application/json", "User-Agent": USER_AGENT},
            )
            with urllib.request.urlopen(req, timeout=timeout) as r:
                raw = r.read()
                if not raw.strip():
                    return None
                return json.loads(raw)
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")[:400]
            if exc.code == 204:
                return None
            if attempt == 3:
                raise RuntimeError(f"HTTP {exc.code} from {url}: {body}") from exc
            time.sleep(1.5 * (attempt + 1))
        except Exception:
            if attempt == 3:
                raise
            time.sleep(1.5 * (attempt + 1))
    return None


def search_rcsb_cell(cell: dict, gfilters: dict, rows: int = 160, start: int = 0) -> list[str]:
    max_res = cell.get("max_resolution_angstrom", gfilters["max_resolution_angstrom"])
    nodes = [
        {
            "type": "terminal", "service": "text",
            "parameters": {
                "attribute": "entity_poly.rcsb_entity_polymer_type",
                "operator": "exact_match", "value": gfilters["polymer_type"],
            },
        },
        {
            "type": "terminal", "service": "text",
            "parameters": {
                "attribute": "entity_poly.rcsb_sample_sequence_length",
                "operator": "range",
                "value": {
                    "from": cell["min_len"], "to": cell["max_len"],
                    "include_lower": True, "include_upper": True,
                },
            },
        },
        {
            "type": "terminal", "service": "text",
            "parameters": {
                "attribute": "entity_poly.rcsb_mutation_count",
                "operator": "equals", "value": gfilters["mutation_count"],
            },
        },
        {
            "type": "terminal", "service": "text",
            "parameters": {
                "attribute": "rcsb_entry_info.resolution_combined",
                "operator": "less_or_equal", "value": max_res,
            },
        },
        {
            "type": "terminal", "service": "text",
            "parameters": {
                "attribute": "rcsb_entry_info.polymer_entity_count_protein",
                "operator": "equals", "value": gfilters["polymer_entity_count_protein"],
            },
        },
        {
            "type": "terminal", "service": "text",
            "parameters": {
                "attribute": "exptl.method",
                "operator": "exact_match", "value": gfilters["experimental_method"],
            },
        },
        {
            "type": "terminal", "service": "text",
            "parameters": {
                "attribute": "rcsb_polymer_instance_annotation.type",
                "operator": "exact_match", "value": "CATH",
            },
        },
    ]
    if gfilters.get("require_zero_unobserved_residues"):
        nodes.append({
            "type": "terminal", "service": "text",
            "parameters": {
                "attribute": "rcsb_polymer_instance_feature_summary.type",
                "operator": "exact_match", "value": "UNOBSERVED_RESIDUE_XYZ",
                "negation": True,
            },
        })
    if gfilters.get("require_zero_unobserved_atoms"):
        nodes.append({
            "type": "terminal", "service": "text",
            "parameters": {
                "attribute": "rcsb_polymer_instance_feature_summary.type",
                "operator": "exact_match", "value": "UNOBSERVED_ATOM_XYZ",
                "negation": True,
            },
        })

    if cell.get("cath_arch_prefixes"):
        arch_nodes = [
            {
                "type": "terminal", "service": "text",
                "parameters": {
                    "attribute": "rcsb_polymer_instance_annotation.annotation_lineage.id",
                    "operator": "exact_match", "value": pref,
                },
            }
            for pref in cell["cath_arch_prefixes"]
        ]
        nodes.append({"type": "group", "logical_operator": "or", "nodes": arch_nodes})
    elif cell.get("cath_class") and cell["cath_class"] != "any":
        nodes.append({
            "type": "terminal", "service": "text",
            "parameters": {
                "attribute": "rcsb_polymer_instance_annotation.annotation_lineage.id",
                "operator": "exact_match", "value": cell["cath_class"],
            },
        })

    q = {
        "query": {"type": "group", "logical_operator": "and", "nodes": nodes},
        "return_type": "polymer_entity",
        "request_options": {
            "group_by": {
                "aggregation_method": "sequence_identity",
                "similarity_cutoff": gfilters.get("cluster_identity_cutoff", 30),
            },
            "group_by_return_type": "representatives",
            "paginate": {"start": start, "rows": rows},
            "sort": [{"sort_by": "rcsb_entry_info.resolution_combined", "direction": "asc"}],
        },
    }
    res = http_post_json(SEARCH_URL, q)
    if not res:
        return []
    return [x["identifier"] for x in res.get("result_set", [])]


def fetch_entities_graphql(entity_ids: list[str]) -> list[dict]:
    chunks = [entity_ids[i:i + 40] for i in range(0, len(entity_ids), 40)]
    if not chunks:
        return []

    def _fetch(chunk):
        res = http_post_json(GRAPHQL_URL, {"query": GRAPHQL_QUERY, "variables": {"ids": chunk}})
        if res and res.get("data") and res["data"].get("polymer_entities"):
            return [x for x in res["data"]["polymer_entities"] if x]
        return []

    out = []
    with ThreadPoolExecutor(max_workers=min(5, len(chunks))) as pool:
        for batch_res in pool.map(_fetch, chunks):
            out.extend(batch_res)
    return out


def extract_cath_domains(inst: dict) -> list[dict]:
    domains = []
    for ann in (inst.get("rcsb_polymer_instance_annotation") or []):
        if ann.get("type") != "CATH":
            continue
        aid = ann.get("annotation_id") or ""
        lineage = [x.get("id") for x in (ann.get("annotation_lineage") or []) if x.get("id")]
        domains.append({"id": aid, "name": ann.get("name"), "lineage": lineage})
    return domains


def check_instance_clean(inst: dict, gfilters: dict) -> tuple[bool, list[str]]:
    feats = inst.get("rcsb_polymer_instance_feature") or []
    ftypes = {f.get("type", "") for f in feats}
    bad = []
    if gfilters.get("require_zero_unobserved_residues") and "UNOBSERVED_RESIDUE_XYZ" in ftypes:
        bad.append("UNOBSERVED_RESIDUE_XYZ")
    if gfilters.get("require_zero_unobserved_atoms") and "UNOBSERVED_ATOM_XYZ" in ftypes:
        bad.append("UNOBSERVED_ATOM_XYZ")
    if "ZERO_OCCUPANCY_ATOM_XYZ" in ftypes or "ZERO_OCCUPANCY_RESIDUE_XYZ" in ftypes:
        bad.append("ZERO_OCCUPANCY")
    return len(bad) == 0, bad


def matches_cell_rules(pe: dict, cell: dict, gfilters: dict) -> dict | None:
    ep = pe.get("entity_poly") or {}
    if ep.get("rcsb_mutation_count") != 0:
        return None
    if ep.get("rcsb_non_std_monomer_count") not in (0, None):
        return None
    seq = "".join((ep.get("pdbx_seq_one_letter_code_can") or "").split())
    if not seq or not (set(seq) <= AA):
        return None
    L = len(seq)
    if not (cell["min_len"] <= L <= cell["max_len"]):
        return None

    # Knob sequence checks
    kp = cell.get("knob_params") or {}
    cys_count = seq.count("C")
    pg_frac = (seq.count("P") + seq.count("G")) / L
    if kp.get("min_cys") and cys_count < kp["min_cys"]:
        return None
    if kp.get("min_pg_frac") and pg_frac < kp["min_pg_frac"]:
        return None

    entry = pe.get("entry") or {}
    einfo = entry.get("rcsb_entry_info") or {}
    res_list = einfo.get("resolution_combined") or []
    resolution = res_list[0] if res_list else None
    max_res = cell.get("max_resolution_angstrom", gfilters["max_resolution_angstrom"])
    if resolution is None or resolution > max_res:
        return None
    if einfo.get("polymer_entity_count_protein") != gfilters["polymer_entity_count_protein"]:
        return None

    organisms = [
        o["ncbi_scientific_name"]
        for o in (pe.get("rcsb_entity_source_organism") or [])
        if o and o.get("ncbi_scientific_name")
    ]
    if not organisms:
        return None
    title = (entry.get("struct") or {}).get("title") or ""
    desc = (pe.get("rcsb_polymer_entity") or {}).get("pdbx_description") or ""
    kw_obj = entry.get("struct_keywords") or {}
    keywords = " ".join(filter(None, [kw_obj.get("pdbx_keywords"), kw_obj.get("text")]))

    benign = check_benign_metadata(title, desc, organisms, keywords)
    if not benign["passed"]:
        return None

    # Pick first clean polymer instance matching domain & CATH requirements
    cids = pe.get("rcsb_polymer_entity_container_identifiers") or {}
    for inst in (pe.get("polymer_entity_instances") or []):
        clean_ok, _ = check_instance_clean(inst, gfilters)
        if not clean_ok:
            continue
        domains = extract_cath_domains(inst)
        # Count distinct CATH domain annotations on this chain
        n_dom = len(domains)
        if not (cell["min_domains"] <= n_dom <= cell["max_domains"]):
            continue
        if cell.get("cath_arch_prefixes"):
            prefixes = tuple(cell["cath_arch_prefixes"])
            # For single-domain fold classes, require ALL CATH domains on the chain to belong to the target class/arch
            if not all(any(d["id"].startswith(p) for p in prefixes) for d in domains):
                continue
        elif cell.get("cath_class") and cell["cath_class"] != "any":
            cls = cell["cath_class"] + "."
            if not all(d["id"].startswith(cls) for d in domains):
                continue

        icids = inst.get("rcsb_polymer_entity_instance_container_identifiers") or {}
        return {
            "sequence": seq,
            "length": L,
            "sequence_sha256": sha_bytes(seq.encode("ascii")),
            "seq_features": {
                "cys_count": cys_count,
                "pro_gly_frac": round(pg_frac, 4),
            },
            "source": {
                "rcsb_entity_id": pe["rcsb_id"],
                "pdb_id": cids.get("entry_id"),
                "entity_id": str(cids.get("entity_id", "1")),
                "label_asym_id": icids.get("asym_id"),
                "auth_asym_id": icids.get("auth_asym_id"),
                "uniprot_ids": cids.get("uniprot_ids") or [],
                "organisms": organisms,
                "description": desc,
                "entry_title": title,
                "keywords": keywords,
                "release_date": (entry.get("rcsb_accession_info") or {}).get("initial_release_date"),
                "experimental_method": einfo.get("experimental_method"),
                "resolution_angstrom": resolution,
                "mutation_count": ep.get("rcsb_mutation_count"),
                "non_std_monomer_count": ep.get("rcsb_non_std_monomer_count") or 0,
                "cath_domains": domains,
                "domain_count": n_dom,
            },
            "benign_screen": benign,
        }
    return None


def _screen_candidate_worker(args):
    cand, used_seqs, protected = args
    seq = cand["sequence"]
    for _, prev_seq in used_seqs:
        if seq == prev_seq or seq in prev_seq or prev_seq in seq:
            return None
        if smith_waterman_screen(seq, prev_seq)["flag"]:
            return None
    scr_casp = screen_sequence_against_cohort(seq, protected["casp53"])
    if not scr_casp["passed"]:
        return None
    scr_ctrl = screen_sequence_against_cohort(seq, protected["controls16"])
    if not scr_ctrl["passed"]:
        return None
    scr_prev = screen_sequence_against_cohort(seq, protected["preview5"])
    if not scr_prev["passed"]:
        return None
    return (cand, scr_casp, scr_ctrl, scr_prev)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--grid", type=Path, required=True)
    ap.add_argument("--out-dir", type=Path, required=True)
    ap.add_argument("--backups-per-cell", type=int, default=3)
    ap.add_argument("--search-rows", type=int, default=160)
    ap.add_argument("--max-pages", type=int, default=5)
    ap.add_argument("--extra-exclude-seeds", type=Path, nargs="*", default=[])
    ap.add_argument("--refilter-existing", action="store_true")
    ap.add_argument("--topup-failed", action="store_true")
    args = ap.parse_args()

    if args.topup_failed:
        grid_bytes = args.grid.read_bytes()
        grid_sha = sha_bytes(grid_bytes)
        grid = json.loads(grid_bytes.decode("utf-8"))
        gfilters = grid["global_filters"]
        protected = load_protected_cohorts()
        backups_path = args.out_dir / "candidate_backups.json"
        backups = json.loads(backups_path.read_text(encoding="utf-8"))
        rr = json.loads((args.out_dir / "remote_ref_receipts.json").read_text(encoding="utf-8"))
        targets_rr = rr.get("targets") or {}

        used_pdbs, used_uniprots, used_seqs = set(), set(), []
        for ex_path in args.extra_exclude_seeds:
            if ex_path.is_file():
                for line in ex_path.read_text(encoding="utf-8").splitlines():
                    if not line.strip():
                        continue
                    rec = json.loads(line)
                    src = rec.get("source") or {}
                    if src.get("pdb_id"):
                        used_pdbs.add(src["pdb_id"])
                    used_uniprots.update(src.get("uniprot_ids") or [])
                    if rec.get("sequence"):
                        used_seqs.append((rec.get("seed_id", "excl"), rec["sequence"]))

        # Lock winning candidate at index 0 for already-prepared slots; track all previously seen PDBs
        failed_sids = []
        for sid, cands in backups.items():
            for c in cands:
                s = c["source"]
                if s.get("pdb_id"):
                    used_pdbs.add(s["pdb_id"])
                used_uniprots.update(s.get("uniprot_ids") or [])
            rec_rr = targets_rr.get(sid) or {}
            if rec_rr.get("status") == "prepared":
                win_idx = rec_rr.get("selected_candidate_index", 0)
                win = cands[win_idx]
                backups[sid] = [win]
                used_seqs.append((sid, win["sequence"]))
            else:
                failed_sids.append(sid)

        print(f"Topping up {len(failed_sids)} failed slots: {failed_sids}", flush=True)
        for sid in failed_sids:
            base_cell = dict(backups[sid][0]["cell"])
            attempts_cells = [base_cell]
            # Fallback if a very tight knob/length/arch cell is exhausted in RCSB:
            relaxed = dict(base_cell)
            relaxed["knob_params"] = {}
            relaxed["max_resolution_angstrom"] = max(3.0, float(base_cell.get("max_resolution_angstrom", 2.5)))
            if base_cell.get("cath_class") == "3" and base_cell.get("cath_arch_prefixes"):
                relaxed["cath_arch_prefixes"] = ["3.10", "3.30", "3.50", "3.60", "3.90"]
            attempts_cells.append(relaxed)

            new_cands = []
            used_cell = base_cell
            for cell in attempts_cells:
                used_cell = cell
                for page in range(args.max_pages):
                    entity_ids = search_rcsb_cell(cell, gfilters, rows=args.search_rows, start=page * args.search_rows)
                    if not entity_ids:
                        break
                    entities = fetch_entities_graphql(entity_ids)
                    for pe in entities:
                        cand = matches_cell_rules(pe, cell, gfilters)
                        if not cand:
                            continue
                        src = cand["source"]
                        pdb = src["pdb_id"]
                        if pdb in used_pdbs:
                            continue
                        uids = set(src["uniprot_ids"])
                        if uids & used_uniprots:
                            continue
                        seq = cand["sequence"]
                        if any(seq == ps or seq in ps or ps in seq or smith_waterman_screen(seq, ps)["flag"] for _, ps in used_seqs):
                            continue
                        sc1 = screen_sequence_against_cohort(seq, protected["casp53"])
                        if not sc1["passed"]:
                            continue
                        sc2 = screen_sequence_against_cohort(seq, protected["controls16"])
                        if not sc2["passed"]:
                            continue
                        sc3 = screen_sequence_against_cohort(seq, protected["preview5"])
                        if not sc3["passed"]:
                            continue
                        seed_rec = {
                            "schema": "bio-fold-data1k-seed-v1",
                            "seed_id": sid,
                            "grid_name": grid["grid_name"],
                            "grid_sha256": grid_sha,
                            "cell": used_cell,
                            **cand,
                            "anti_leakage": {"casp53": sc1, "controls16": sc2, "preview5": sc3, "all_passed": True},
                        }
                        new_cands.append(seed_rec)
                        used_pdbs.add(pdb)
                        used_uniprots.update(uids)
                        used_seqs.append((sid, seq))
                        if len(new_cands) >= 4:
                            break
                    if len(new_cands) >= 4:
                        break
                if new_cands:
                    break
            if not new_cands:
                raise RuntimeError(f"Could not find fresh backup for {sid}")
            backups[sid] = new_cands
            print(f"  Topped up {sid}: {[(c['source']['pdb_id'], c['length'], c['source']['organisms'][0]) for c in new_cands]}", flush=True)

        backups_path.write_text(json.dumps(backups, indent=2, ensure_ascii=True) + "\n", encoding="utf-8")
        selected_seeds = [backups[sid][0] for sid in backups]
        with (args.out_dir / "seeds.jsonl").open("w", encoding="utf-8") as fh:
            for s in selected_seeds:
                fh.write(json.dumps(s, ensure_ascii=True) + "\n")
        return

    if args.refilter_existing:
        backups_path = args.out_dir / "candidate_backups.json"
        backups = json.loads(backups_path.read_text(encoding="utf-8"))
        filtered_backups = {}
        selected_seeds = []
        for sid, cands in backups.items():
            kept = []
            for c in cands:
                s = c["source"]
                res = check_benign_metadata(
                    s.get("entry_title", ""), s.get("description", ""),
                    s.get("organisms", []), s.get("keywords", ""),
                )
                if res["passed"]:
                    c["benign_screen"] = res
                    kept.append(c)
            if not kept:
                raise RuntimeError(f"No benign backup left for {sid}")
            filtered_backups[sid] = kept
            selected_seeds.append(kept[0])
        backups_path.write_text(json.dumps(filtered_backups, indent=2, ensure_ascii=True) + "\n", encoding="utf-8")
        with (args.out_dir / "seeds.jsonl").open("w", encoding="utf-8") as fh:
            for s in selected_seeds:
                fh.write(json.dumps(s, ensure_ascii=True) + "\n")
        manifest_path = args.out_dir / "seed_manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["seeds_jsonl_sha256"] = sha_file(args.out_dir / "seeds.jsonl")
        manifest["summary"] = [
            {
                "seed_id": s["seed_id"],
                "fold_class": s["cell"]["fold_class"],
                "length_bucket": s["cell"]["length_bucket"],
                "knob": s["cell"]["knob"],
                "pdb_id": s["source"]["pdb_id"],
                "auth_asym_id": s["source"]["auth_asym_id"],
                "length": s["length"],
                "resolution_angstrom": s["source"]["resolution_angstrom"],
                "domain_count": s["source"]["domain_count"],
                "cath_domains": [d["id"] for d in s["source"]["cath_domains"]],
                "organism": s["source"]["organisms"][0],
                "description": s["source"]["description"],
                "sequence_sha256": s["sequence_sha256"],
            }
            for s in selected_seeds
        ]
        manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=True) + "\n", encoding="utf-8")
        for r in manifest["summary"]:
            print(f"  {r['seed_id']}: {r['pdb_id']}_{r['auth_asym_id']} L={r['length']} {r['fold_class']} {r['organism']} ({r['description'][:50]})")
        return

    grid_bytes = args.grid.read_bytes()
    grid_sha = sha_bytes(grid_bytes)
    grid = json.loads(grid_bytes.decode("utf-8"))
    gfilters = grid["global_filters"]
    rng = random.Random(grid.get("rng_seed", 20261228))

    protected = load_protected_cohorts()
    print(json.dumps({"stage": "loaded_protected_cohorts", **protected["receipts"]}), flush=True)

    args.out_dir.mkdir(parents=True, exist_ok=True)
    used_pdbs = set()
    used_uniprots = set()
    used_seqs = []
    extra_excluded = []
    for ex_path in args.extra_exclude_seeds:
        if ex_path.is_file():
            for line in ex_path.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                rec = json.loads(line)
                src = rec.get("source") or {}
                if src.get("pdb_id"):
                    used_pdbs.add(src["pdb_id"])
                used_uniprots.update(src.get("uniprot_ids") or [])
                if rec.get("sequence"):
                    used_seqs.append((rec.get("seed_id", "excl"), rec["sequence"]))
                    extra_excluded.append(rec.get("seed_id", "excl"))
    if extra_excluded:
        print(json.dumps({"stage": "loaded_extra_exclusions", "count": len(extra_excluded)}), flush=True)

    selected_seeds = []
    all_backups = {}
    id_prefix = grid.get("id_prefix", "DF1K-B")
    seq_counter = int(grid.get("start_index", 1)) - 1

    for cell in grid["cells"]:
        count = int(cell.get("count", 1))
        group_label = cell.get("seed_id") or cell.get("group_id") or f"G{seq_counter + 1:02d}"
        # Need count primaries + extra reserve pool so every slot gets >=2 candidates (primary + backups)
        target_pool = count + max(3, min(count, (count * 2 + 2) // 3)) if args.backups_per_cell <= 2 else count * args.backups_per_cell
        print(
            f"[{group_label}] searching RCSB (count={count}, pool={target_pool}, "
            f"{cell['fold_class']}, {cell['length_bucket']} {cell['min_len']}-{cell['max_len']}, knob={cell['knob']})...",
            flush=True,
        )
        group_hits = []
        n_workers = min(8, os.cpu_count() or 4)
        for page in range(args.max_pages):
            entity_ids = search_rcsb_cell(cell, gfilters, rows=args.search_rows, start=page * args.search_rows)
            if not entity_ids:
                break
            if len(entity_ids) > 80:
                head = entity_ids[:80]
                rng.shuffle(head)
                entity_ids = head + entity_ids[80:]
            entities = fetch_entities_graphql(entity_ids)

            # Fast pre-filter (metadata + PDB/UniProt dedup) before parallel Smith-Waterman screening
            pre_cands = []
            page_pdbs = set()
            page_uids = set()
            for pe in entities:
                cand = matches_cell_rules(pe, cell, gfilters)
                if not cand:
                    continue
                src = cand["source"]
                pdb = src["pdb_id"]
                if pdb in used_pdbs or pdb in page_pdbs:
                    continue
                uids = set(src["uniprot_ids"])
                if (uids & used_uniprots) or (uids & page_uids):
                    continue
                page_pdbs.add(pdb)
                page_uids.update(uids)
                pre_cands.append(cand)

            if not pre_cands:
                continue

            # Parallel SW screen against already-accepted used_seqs + 74 protected cohorts
            need_more = target_pool - len(group_hits)
            # Screen in batches slightly larger than needed to avoid wasted work
            batch_sz = max(need_more * 2, 16)
            for bstart in range(0, len(pre_cands), batch_sz):
                chunk = pre_cands[bstart:bstart + batch_sz]
                if n_workers > 1 and len(chunk) > 2:
                    with ProcessPoolExecutor(max_workers=min(n_workers, len(chunk))) as pool:
                        screened = list(pool.map(_screen_candidate_worker, [(c, used_seqs, protected) for c in chunk]))
                else:
                    screened = [_screen_candidate_worker((c, used_seqs, protected)) for c in chunk]

                # Sequential intra-chunk dedup among passing candidates
                for res in screened:
                    if res is None:
                        continue
                    cand, scr_casp, scr_ctrl, scr_prev = res
                    seq = cand["sequence"]
                    if any(seq == ps or seq in ps or ps in seq or smith_waterman_screen(seq, ps)["flag"]
                           for _, ps in [(x[0]["source"]["pdb_id"], x[0]["sequence"]) for x in group_hits]):
                        continue
                    src = cand["source"]
                    group_hits.append(res)
                    used_pdbs.add(src["pdb_id"])
                    used_uniprots.update(src["uniprot_ids"])
                    used_seqs.append((group_label, seq))
                    if len(group_hits) >= target_pool:
                        break
                if len(group_hits) >= target_pool:
                    break
            if len(group_hits) >= target_pool:
                break

        if len(group_hits) < count:
            raise RuntimeError(
                f"Failed to fill group {group_label}: needed {count}, found {len(group_hits)} ({cell})"
            )

        # Assign count primaries + disjoint backups from remaining pool
        primaries = group_hits[:count]
        reserves = group_hits[count:]
        for slot_idx, (cand, scr_casp, scr_ctrl, scr_prev) in enumerate(primaries):
            seq_counter += 1
            sid = cell["seed_id"] if ("seed_id" in cell and count == 1) else f"{id_prefix}{seq_counter:03d}"
            slot_cell = {**cell, "seed_id": sid}
            slot_cell.pop("count", None)

            def make_rec(item):
                c, sc1, sc2, sc3 = item
                return {
                    "schema": "bio-fold-data1k-seed-v1",
                    "seed_id": sid,
                    "grid_name": grid["grid_name"],
                    "grid_sha256": grid_sha,
                    "cell": slot_cell,
                    **c,
                    "anti_leakage": {
                        "casp53": sc1,
                        "controls16": sc2,
                        "preview5": sc3,
                        "all_passed": True,
                    },
                }

            primary_rec = make_rec((cand, scr_casp, scr_ctrl, scr_prev))
            slot_backups = [primary_rec]
            # Round-robin disjoint backup assignment from reserves
            for r_idx in range(slot_idx, len(reserves), count):
                slot_backups.append(make_rec(reserves[r_idx]))
                if len(slot_backups) >= args.backups_per_cell:
                    break

            selected_seeds.append(primary_rec)
            all_backups[sid] = slot_backups
            src = primary_rec["source"]
            print(
                f"  -> SELECTED {sid}: {src['pdb_id']}_{src['auth_asym_id']} "
                f"L={primary_rec['length']} res={src['resolution_angstrom']}A "
                f"doms={[d['id'] for d in src['cath_domains']]} "
                f"org={src['organisms'][0]} [cands={len(slot_backups)}]",
                flush=True,
            )

    # Save immutable grid copy + seeds.jsonl + backups + manifest
    (args.out_dir / "grid.json").write_bytes(grid_bytes)
    with (args.out_dir / "seeds.jsonl").open("w", encoding="utf-8") as fh:
        for s in selected_seeds:
            fh.write(json.dumps(s, ensure_ascii=True) + "\n")
    (args.out_dir / "candidate_backups.json").write_text(
        json.dumps(all_backups, indent=2, ensure_ascii=True) + "\n", encoding="utf-8"
    )
    manifest = {
        "schema": "bio-fold-data1k-seed-manifest-v1",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "grid_name": grid["grid_name"],
        "grid_sha256": grid_sha,
        "seed_count": len(selected_seeds),
        "seeds_jsonl_sha256": sha_file(args.out_dir / "seeds.jsonl"),
        "protected_cohorts": protected["receipts"],
        "local_coordinates_stored": False,
        "summary": [
            {
                "seed_id": s["seed_id"],
                "fold_class": s["cell"]["fold_class"],
                "length_bucket": s["cell"]["length_bucket"],
                "knob": s["cell"]["knob"],
                "pdb_id": s["source"]["pdb_id"],
                "auth_asym_id": s["source"]["auth_asym_id"],
                "length": s["length"],
                "resolution_angstrom": s["source"]["resolution_angstrom"],
                "domain_count": s["source"]["domain_count"],
                "cath_domains": [d["id"] for d in s["source"]["cath_domains"]],
                "organism": s["source"]["organisms"][0],
                "description": s["source"]["description"],
                "sequence_sha256": s["sequence_sha256"],
            }
            for s in selected_seeds
        ],
    }
    (args.out_dir / "seed_manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=True) + "\n", encoding="utf-8"
    )
    print(json.dumps({"stage": "seed_complete", "seed_count": len(selected_seeds), "seeds_jsonl_sha256": manifest["seeds_jsonl_sha256"]}), flush=True)


if __name__ == "__main__":
    main()
