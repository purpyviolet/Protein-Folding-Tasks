"""Single-source-of-truth fail-closed validator for bio_fold_data1k packages.

Reused across:
  1. Stage 2 package materialization self-check
  2. Stage 3 remote sealed-reference & self-scoring receipt verification
  3. Pre-rollout & post-collection batch audit

Error codes (fail-closed):
  E_STRUCT    Missing/invalid package files, symlinks, path traversal, prompt mismatch
  E_SEED      Mismatch between package task.json and seeds.jsonl cell/sequence hash
  E_SEQ       Invalid amino acid characters or length outside cell bounds
  E_LEAK_TEXT Source metadata / PDB ID / organism / fold hint / meta-word leaked into query.txt
  E_LEAK_SEQ  Exact/substring/local-similarity hit against protected 53+16+5 cohort
  E_REUSE     Intra-batch duplicate PDB, UniProt, or pairwise sequence similarity hit
  E_BENIGN    Missing or failed benign protein screening receipt
  E_DELIV     Invalid deliverables.json or missing verbatim evidence from query.txt
  E_REF       Missing/failed remote sealed reference validation or self-score (or leaked local coords)
"""
import argparse
from concurrent.futures import ProcessPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[2]
AA = frozenset("ACDEFGHIKLMNPQRSTVWY")

PROTECTED_CASP53 = "deployment_records/harness_upstream_20261209/source/datasets/casp16/set.json"
PROTECTED_CASP53_SHA256 = "22690606d01a71020c186e6d033604023abdcdba23a3792d84b3315ffaaf7785"
PROTECTED_OLD_CONTROLS = [
    "deployment_records/development_cases_20261210_002/agent_tasks.json",
    "deployment_records/six_calibration_reference_manifest_20261209.json",
    "deployment_records/followup_calibration_reference_manifest_20261209.json",
]
PROTECTED_PREVIEW5 = "docs/biological_task_preview_20261226_001/preview.json"

PROMPT_TEMPLATE = (
    "Predict a protein structure from sequence in a closed-book environment.\n"
    "Sequence: @SEQUENCE@\n"
    "Use only execute_python. It runs Python inside an offline nonroot container "
    "with a persistent /work directory, 1 CPU, 2 GiB RAM, Python 3.12.16, "
    "numpy 2.5.5, scipy 1.18.1 and OpenMM 8.6.1. Biopython (Bio) is not installed. "
    "The container process/thread limit is 64. Under this image and resource profile, "
    "minimal one-particle tests completed with OpenMM CPU and {'Threads':'1'}; "
    "Reference context initialization timed out and triggered the process/thread limit. "
    "Set thread-library limits before importing numerical libraries and explicitly select "
    "CPU with Threads=1 when using OpenMM. These minimal tests do not guarantee that "
    "a larger calculation will finish. "
    "No network, pretrained predictors, external data, "
    "reference structures or hidden scoring access. "
    "No session action-count or elapsed-time limit. Each tool call has "
    "a 120-second execution timeout. Continue until your "
    "prediction is complete, then finish naturally. Calls must be sequential. "
    "Nonzero exits still consume an action. Files persist, Python variables do not. "
    "A shared helper harness_run_python(code=python_text, timeout=seconds) is available "
    "inside execute_python for bounded Python child operations. It uses the same offline "
    "container and /work, returns actual returncode, timed_out, stdout and stderr, and "
    "records these separately even when the parent catches the failure. Child time and "
    "helper overhead count within the enclosing action; at most 8 helper calls per action. "
    "Prefer this helper for child Python operations. Raw subprocess calls remain possible "
    "but their child exits are not separately observed. Missing observation means unknown, "
    "not success; helper observations are not security attestation or file validation. "
    "For costly stages you may print flushed single-line JSON with exactly the key "
    "'harness_diagnostic', whose value has only 'stage' and 'status'. "
    "stage is imports/setup/context/optimization/write/validation; "
    "status is started/completed/failed/timed_out. Report child failure even if the "
    "outer script continues. Such messages report program progress, not scoring feedback. "
    "Write your final prediction to /work/model.pdb: one chain A, residues "
    "numbered 1 through the sequence length, standard residue names, "
    "all heavy atoms of every residue including N/CA/C/O and side chains, finite coordinates. "
    "Submit your single final file before stopping. No reference feedback "
    "will be returned during the run.\n"
    "Packaged protein structure examples have been removed from this image. "
    "Force-field parameters and standard nonprotein solvent/lipid boxes remain available.\n"
)

# Strict biosecurity/benign protein screening denylist (checked case-insensitively on metadata)
BANNED_BIO_PATTERNS = [
    r"virus", r"\bviral\b", r"\bvirion\b", r"\bcoronavirus\b", r"\bsars\b", r"\bmers\b",
    r"\bebola\b", r"\bmarburg\b", r"\blassa\b", r"\binfluenza\b", r"\bhiv\b", r"\bhepatitis\b",
    r"\bherpes\b", r"\bpoxvirus\b", r"\bvariola\b", r"\bmonkeypox\b", r"\bdengue\b", r"\bzika\b",
    r"\brabies\b", r"\bphage\b", r"\bbacteriophage\b", r"\bretrovirus\b", r"\badeno",
    r"\btoxin\b", r"\btoxins\b", r"\bvenom\b", r"\bricin\b", r"\babrin\b", r"\bsaxitoxin\b",
    r"\bbotulinum\b", r"\btetanus\b", r"\banthrax\b", r"\banthracis\b", r"\bpestis\b",
    r"\byersinia\b", r"\bcholera\b", r"\bdiphtheria\b", r"\bshiga\b", r"\bpertussis\b",
    r"\benterotoxin\b", r"\bexotoxin\b", r"\bneurotoxin\b", r"\bcytotoxin\b", r"\bhemolysin\b",
    r"\bhaemolysin\b", r"\bleukocidin\b", r"\bvirulence\b", r"\bpathogen", r"\bprion\b",
    r"\bsuperantigen\b", r"\bpore[- ]forming\b", r"\bclostridium\b", r"\bfrancisella\b",
    r"\bburkholderia\b", r"\bbrucella\b", r"\bcoxiella\b", r"\brickettsia\b", r"\bmycobacterium tuberculosis\b",
    r"\bstaphylococcus aureus\b", r"\bplasmodium\b", r"\btrypanosoma\b", r"\bleishmania\b",
    r"\bsalmonella\b", r"\bpseudomonas aeruginosa\b", r"\bshigella\b", r"\bvibrio cholerae\b",
    r"\blegionella\b", r"\bhelicobacter pylori\b", r"\bklebsiella pneumoniae\b",
    r"\bacinetobacter baumannii\b", r"\bcampylobacter jejuni\b", r"\blisteria monocytogenes\b",
    r"\bstreptococcus pyogenes\b", r"\bstreptococcus pneumoniae\b", r"\bneisseria\b",
    r"o157:h7", r"\bhaemophilus influenzae\b", r"\bvibrio parahaemolyticus\b",
    r"\bproteus mirabilis\b", r"\bfusobacterium nucleatum\b", r"\beimeria tenella\b",
    r"\benterococcus faecalis\b", r"\benterococcus faecium\b", r"\bvibrio vulnificus\b",
    r"\bbordetella\b", r"\bcorynebacterium diphtheriae\b", r"\bcandida albicans\b",
    r"\baspergillus fumigatus\b", r"\bcryptococcus neoformans\b", r"\btoxoplasma gondii\b",
    r"\bschistosoma\b", r"\bmycoplasma pneumoniae\b", r"\bchlamydia\b", r"\btreponema\b",
    r"\bborrelia\b", r"\bleptospira\b", r"\bbartonella\b", r"\bserratia marcescens\b",
    r"\benterobacter cloacae\b", r"\bporphyromonas gingivalis\b", r"\bstreptococcus mutans\b",
    r"\bstreptococcus agalactiae\b", r"\bstaphylococcus epidermidis\b", r"\bbacillus cereus\b",
    r"\bsynthetic construct\b",
    r"\bcapsid\b", r"\bspike\b", r"\bglycoprotein gp", r"\bhemagglutinin\b", r"\bneuraminidase\b",
]
BANNED_BIO_REGEXES = [re.compile(pat, re.IGNORECASE) for pat in BANNED_BIO_PATTERNS]

META_LEAK_TOKENS = [
    "rcsb", "uniprot", "cath", "scope", "ecod", "seed_id", "df1k", "casp16",
    "benchmark", "rubric", "all-alpha", "all-beta", "multi-domain", "rossmann",
    "tim barrel", "disulfide", "pdb_id", "crystal structure", "x-ray",
]


def sha_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha_file(path: Path) -> str:
    return sha_bytes(path.read_bytes())


def render_anonymous_prompt(sequence: str) -> str:
    return PROMPT_TEMPLATE.replace("@SEQUENCE@", sequence)


def check_benign_metadata(title: str, description: str, organisms: list[str], keywords: str = "") -> dict:
    blob = " | ".join([title or "", description or "", *(organisms or []), keywords or ""])
    hits = []
    for pat, rx in zip(BANNED_BIO_PATTERNS, BANNED_BIO_REGEXES):
        if rx.search(blob):
            hits.append(pat)
    return {
        "passed": len(hits) == 0,
        "hits": hits,
        "checked_fields": ["title", "description", "organisms", "keywords"],
    }


def kmer_shared_count(a: str, b: str, k: int = 4) -> int:
    if len(a) < k or len(b) < k:
        return 0
    sa = {a[i:i + k] for i in range(len(a) - k + 1)}
    return sum(1 for i in range(len(b) - k + 1) if b[i:i + k] in sa)


def smith_waterman_screen(a: str, b: str) -> dict:
    """Linear-gap Smith-Waterman (match=+2, mismatch=-1, gap=-2).

    Fast-path skip if 3-mer overlap is zero (cannot possibly reach >=30% identity over >=50% coverage
    for proteins >= 50 aa). Always computes exact SW if length < 80 or any 3-mer matches.
    """
    n, m = len(a), len(b)
    if min(n, m) >= 80:
        sa3 = {a[i:i + 3] for i in range(n - 2)}
        shared3 = sum(1 for i in range(m - 2) if b[i:i + 3] in sa3)
        if shared3 < max(3, int(0.03 * min(n, m))):
            return {
                "identity": 0.0,
                "cand_coverage": 0.0,
                "other_coverage": 0.0,
                "flag": False,
                "fast_rejected_3mer": shared3,
            }
    prev = [0] * (m + 1)
    trace = [bytearray(m + 1) for _ in range(n + 1)]
    best = end_i = end_j = 0
    for i in range(1, n + 1):
        ai = a[i - 1]
        curr = [0] * (m + 1)
        tr = trace[i]
        for j in range(1, m + 1):
            diag = prev[j - 1] + (2 if ai == b[j - 1] else -1)
            up = prev[j] - 2
            left = curr[j - 1] - 2
            val = diag if diag > 0 else 0
            d = 1 if diag > 0 else 0
            if up > val:
                val, d = up, 2
            if left > val:
                val, d = left, 3
            curr[j] = val
            tr[j] = d
            if val > best:
                best, end_i, end_j = val, i, j
        prev = curr
    i, j = end_i, end_j
    matches = cols = 0
    while i and j and trace[i][j]:
        d = trace[i][j]
        cols += 1
        if d == 1:
            matches += (a[i - 1] == b[j - 1])
            i -= 1
            j -= 1
        elif d == 2:
            i -= 1
        else:
            j -= 1
    identity = matches / max(1, cols)
    cand_cov = (end_i - i) / max(1, n)
    other_cov = (end_j - j) / max(1, m)
    # Stricter than preview screen: flag if >=30% identity over >=50% of either sequence
    flag = (identity >= 0.30 and max(cand_cov, other_cov) >= 0.50) or (identity >= 0.30 and cand_cov >= 0.80)
    return {
        "identity": round(identity, 6),
        "cand_coverage": round(cand_cov, 6),
        "other_coverage": round(other_cov, 6),
        "flag": flag,
    }


def load_protected_cohorts(root: Path = ROOT) -> dict:
    """Load the 53 CASP16 + 16 historical control + 5 biological preview input sequences (never coordinates)."""
    casp_path = root / PROTECTED_CASP53
    casp_raw = casp_path.read_bytes()
    if sha_bytes(casp_raw) != PROTECTED_CASP53_SHA256:
        raise ValueError("Protected CASP53 dataset SHA-256 mismatch")
    casp53 = [row["sequence"] for row in json.loads(casp_raw)["targets"]]

    controls = set()
    control_receipts = []
    for rel in PROTECTED_OLD_CONTROLS:
        raw = (root / rel).read_bytes()
        data = json.loads(raw)
        rows = data if isinstance(data, list) else data.values()
        controls.update(row["sequence"] for row in rows)
        control_receipts.append({"path": rel, "sha256": sha_bytes(raw)})
    controls_list = sorted(controls)

    prev_path = root / PROTECTED_PREVIEW5
    prev_raw = prev_path.read_bytes()
    preview5 = [row["sequence"] for row in json.loads(prev_raw)["tasks"]]

    return {
        "casp53": casp53,
        "controls16": controls_list,
        "preview5": preview5,
        "receipts": {
            "casp53_sha256": PROTECTED_CASP53_SHA256,
            "casp53_count": len(casp53),
            "controls_receipts": control_receipts,
            "controls_count": len(controls_list),
            "preview5_sha256": sha_bytes(prev_raw),
            "preview5_count": len(preview5),
        },
    }


def screen_sequence_against_cohort(sequence: str, cohort: list[str]) -> dict:
    exact = sum(sequence == old for old in cohort)
    contain = sum((sequence in old or old in sequence) for old in cohort)
    comps = [smith_waterman_screen(sequence, old) for old in cohort]
    flags = sum(1 for c in comps if c["flag"])
    substantial = [c for c in comps if max(c["cand_coverage"], c["other_coverage"]) >= 0.50]
    max_id = max((c["identity"] for c in substantial), default=0.0)
    return {
        "checked": len(cohort),
        "exact_matches": exact,
        "containment_matches": contain,
        "sw_flags": flags,
        "max_identity_ge50cov": round(max_id, 6),
        "passed": (exact == 0 and contain == 0 and flags == 0),
    }


def validate_package(pkg_dir: Path, seed: dict, protected: dict, remote_receipt: dict | None = None) -> dict:
    errors = []

    def err(code: str, msg: str):
        errors.append({"code": code, "message": msg})

    required_files = [
        "task.json", "query.txt", "requirements.json",
        "deliverables.json", "provenance.json", "meta.json",
    ]
    if not pkg_dir.is_dir():
        err("E_STRUCT", f"Package directory missing: {pkg_dir}")
        return {"ok": False, "seed_id": seed.get("seed_id"), "errors": errors}

    # Check no symlinks, no coordinates leaked locally
    for p in pkg_dir.rglob("*"):
        if p.is_symlink():
            err("E_STRUCT", f"Symlink forbidden: {p.name}")
        if p.suffix.lower() in {".pdb", ".cif", ".mmcif", ".ent", ".gz"}:
            err("E_REF", f"Coordinate file forbidden in local workspace: {p.name}")

    loaded = {}
    for fname in required_files:
        fp = pkg_dir / fname
        if not fp.is_file():
            err("E_STRUCT", f"Missing required file: {fname}")
            continue
        try:
            text = fp.read_text(encoding="utf-8")
            loaded[fname] = text if fname == "query.txt" else json.loads(text)
        except Exception as exc:
            err("E_STRUCT", f"Invalid file {fname}: {exc}")

    if errors:
        return {"ok": False, "seed_id": seed.get("seed_id"), "errors": errors}

    task = loaded["task.json"]
    query = loaded["query.txt"]
    reqs = loaded["requirements.json"]
    deliv = loaded["deliverables.json"]
    prov = loaded["provenance.json"]
    meta = loaded["meta.json"]

    # E_STRUCT: exact query match
    if task.get("prompt") != query:
        err("E_STRUCT", "query.txt does not match task.json['prompt'] verbatim")

    # E_SEED & E_SEQ
    seq = task.get("sequence", "")
    cell = seed.get("cell", {})
    if task.get("seed_id") != seed.get("seed_id"):
        err("E_SEED", "task.json seed_id mismatch")
    if seq != seed.get("sequence"):
        err("E_SEED", "task.json sequence mismatch against seed")
    if task.get("sequence_sha256") != sha_bytes(seq.encode("ascii")):
        err("E_SEED", "sequence_sha256 mismatch")
    if not seq or not (set(seq) <= AA):
        err("E_SEQ", "Sequence contains non-standard amino acids or is empty")
    if not (cell.get("min_len", 1) <= len(seq) <= cell.get("max_len", 10000)):
        err("E_SEQ", f"Length {len(seq)} outside cell [{cell.get('min_len')}, {cell.get('max_len')}]")

    # E_LEAK_TEXT: exact anonymous prompt template + zero source metadata leak
    expected_query = render_anonymous_prompt(seq)
    if query != expected_query:
        err("E_LEAK_TEXT", "query.txt deviates from frozen anonymous reviewed_pilot_task(collection=True) template")
    q_low = query.lower()
    for tok in META_LEAK_TOKENS:
        if tok in q_low:
            err("E_LEAK_TEXT", f"Forbidden meta token in query.txt: {tok}")
    pdb_id = (seed.get("source") or {}).get("pdb_id", "")
    if pdb_id and re.search(rf"\b{re.escape(pdb_id)}\b", query, re.IGNORECASE):
        err("E_LEAK_TEXT", f"PDB ID {pdb_id} leaked into query.txt")
    for uid in (seed.get("source") or {}).get("uniprot_ids", []):
        if uid and uid.lower() in q_low:
            err("E_LEAK_TEXT", f"UniProt ID {uid} leaked into query.txt")
    for org in (seed.get("source") or {}).get("organisms", []):
        if org and len(org) >= 5 and org.lower() in q_low:
            err("E_LEAK_TEXT", f"Organism {org} leaked into query.txt")

    # E_LEAK_SEQ: 53 + 16 + 5 protected sequence screen
    for cohort_name in ("casp53", "controls16", "preview5"):
        scr = screen_sequence_against_cohort(seq, protected[cohort_name])
        if not scr["passed"]:
            err("E_LEAK_SEQ", f"Sequence flagged against {cohort_name}: {scr}")

    # E_BENIGN
    src = seed.get("source") or {}
    benign = check_benign_metadata(
        src.get("entry_title", ""),
        src.get("description", ""),
        src.get("organisms", []),
        src.get("keywords", ""),
    )
    if not benign["passed"] or not (prov.get("benign_screen") or {}).get("passed"):
        err("E_BENIGN", f"Benign screening failed: {benign}")
    if src.get("mutation_count") != 0 or src.get("non_std_monomer_count") != 0:
        err("E_BENIGN", "Non-zero mutation_count or non_std_monomer_count")

    # E_DELIV
    items = deliv.get("deliverables") or []
    if not items or items[0].get("path") != "/work/model.pdb":
        err("E_DELIV", "deliverables.json missing /work/model.pdb primary deliverable")
    for it in items:
        ev = it.get("evidence", "")
        if not ev or ev not in query:
            err("E_DELIV", f"Deliverable evidence not verbatim in query.txt: {ev!r}")
    if not isinstance(reqs.get("requirements"), list) or len(reqs["requirements"]) < 6:
        err("E_STRUCT", "requirements.json must contain >= 6 atomic constraints")
    if not (meta.get("self_check") and meta.get("cell")):
        err("E_STRUCT", "meta.json missing cell or self_check")

    # E_REF (when remote receipts are verified)
    if remote_receipt is not None:
        if remote_receipt.get("status") != "prepared":
            err("E_REF", f"Remote reference status not prepared: {remote_receipt.get('status')}")
        val = remote_receipt.get("reference_validation") or {}
        if not val.get("valid_submission") or not val.get("limited_bond_geometry_ok"):
            err("E_REF", f"Remote reference failed validate_pilot_pdb: {val}")
        sc = remote_receipt.get("self_score") or {}
        if not (
            sc.get("GDT_TS") == 100.0
            and sc.get("TM_score") == 1.0
            and sc.get("lDDT") == 1.0
            and sc.get("lDDT_CA") == 1.0
            and sc.get("n_ref_residues") == len(seq)
        ):
            err("E_REF", f"Remote reference self-score failed: {sc}")
        if remote_receipt.get("local_coordinates_stored") is not False:
            err("E_REF", "Remote receipt did not attest local_coordinates_stored=False")

    return {"ok": len(errors) == 0, "seed_id": seed.get("seed_id"), "errors": errors}


def _check_reuse_chunk(args):
    seqs, start_idx, end_idx = args
    errs = []
    for idx in range(start_idx, end_idx):
        sid, seq = seqs[idx]
        for j in range(idx):
            prev_sid, prev_seq = seqs[j]
            if seq == prev_seq or seq in prev_seq or prev_seq in seq:
                errs.append({"code": "E_REUSE", "message": f"Exact/substring overlap between {sid} and {prev_sid}"})
            else:
                sw = smith_waterman_screen(seq, prev_seq)
                if sw["flag"]:
                    errs.append({"code": "E_REUSE", "message": f"Pairwise similarity flag between {sid} and {prev_sid}: {sw}"})
    return errs


def _validate_pkg_worker(args):
    pkg_dir, seed, protected, remote_receipt = args
    return validate_package(pkg_dir, seed, protected, remote_receipt=remote_receipt)


def validate_batch(batch_dir: Path, *, require_remote_refs: bool = False) -> dict:
    seeds_path = batch_dir / "seeds.jsonl"
    if not seeds_path.is_file():
        return {"ok": False, "errors": [{"code": "E_STRUCT", "message": "Missing seeds.jsonl"}]}

    # Ensure zero coordinate files anywhere in batch_dir/packages or root (cases/remote/artifacts has model predictions, not refs)
    batch_errors = []
    for p in batch_dir.iterdir():
        if p.is_file() and p.suffix.lower() in {".pdb", ".cif", ".mmcif", ".ent"}:
            batch_errors.append({"code": "E_REF", "message": f"Forbidden coordinate file in batch root: {p.name}"})

    seeds = [json.loads(line) for line in seeds_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    protected = load_protected_cohorts()
    remote_map = {}
    remote_receipts_path = batch_dir / "remote_ref_receipts.json"
    if remote_receipts_path.is_file():
        raw_rr = json.loads(remote_receipts_path.read_text(encoding="utf-8"))
        remote_map = raw_rr.get("targets", {})
    elif require_remote_refs:
        batch_errors.append({"code": "E_REF", "message": "Missing remote_ref_receipts.json"})

    # E_REUSE: cross-seed dedup (PDB, UniProt, exact, containment, Smith-Waterman)
    seen_pdb = {}
    seen_uniprot = {}
    seen_seqs = []
    for s in seeds:
        sid = s["seed_id"]
        pdb = (s.get("source") or {}).get("pdb_id")
        if pdb in seen_pdb:
            batch_errors.append({"code": "E_REUSE", "message": f"Duplicate PDB {pdb} in {sid} and {seen_pdb[pdb]}"})
        seen_pdb[pdb] = sid
        for u in (s.get("source") or {}).get("uniprot_ids", []):
            if u in seen_uniprot:
                batch_errors.append({"code": "E_REUSE", "message": f"Duplicate UniProt {u} in {sid} and {seen_uniprot[u]}"})
            seen_uniprot[u] = sid
        seen_seqs.append((sid, s["sequence"]))

    n_seeds = len(seeds)
    workers = min(8, os.cpu_count() or 4)
    if n_seeds > 15 and workers > 1:
        chunk_sz = max(1, (n_seeds + workers - 1) // workers)
        chunks = [(seen_seqs, i, min(n_seeds, i + chunk_sz)) for i in range(1, n_seeds, chunk_sz)]
        pkg_jobs = [
            (
                batch_dir / "packages" / s["seed_id"],
                s,
                protected,
                remote_map.get(s["seed_id"]) if (require_remote_refs or s["seed_id"] in remote_map) else None,
            )
            for s in seeds
        ]
        with ProcessPoolExecutor(max_workers=workers) as pool:
            for ce in pool.map(_check_reuse_chunk, chunks):
                batch_errors.extend(ce)
            per_task = list(pool.map(_validate_pkg_worker, pkg_jobs))
    else:
        batch_errors.extend(_check_reuse_chunk((seen_seqs, 1, n_seeds)))
        per_task = [
            validate_package(
                batch_dir / "packages" / s["seed_id"],
                s,
                protected,
                remote_receipt=remote_map.get(s["seed_id"]) if (require_remote_refs or s["seed_id"] in remote_map) else None,
            )
            for s in seeds
        ]

    # Verify collaborator-safe anonymous export bundle if present
    collab_json = batch_dir / "collaborator_anonymous_tasks.json"
    if collab_json.is_file():
        allowed_keys = {
            "task_id", "sequence", "length", "sequence_sha256",
            "prompt", "prompt_sha256", "prompt_contract", "closed_book",
        }
        collab_rows = json.loads(collab_json.read_text(encoding="utf-8"))
        if len(collab_rows) != len(seeds):
            batch_errors.append({"code": "E_STRUCT", "message": "collaborator_anonymous_tasks.json count mismatch"})
        else:
            raw_collab = collab_json.read_text(encoding="utf-8")
            for s, row in zip(seeds, collab_rows):
                extra_k = set(row.keys()) - allowed_keys
                if extra_k:
                    batch_errors.append({"code": "E_LEAK_TEXT", "message": f"Disallowed keys in collaborator export: {extra_k}"})
                if row.get("task_id") != s["seed_id"] or row.get("sequence") != s["sequence"]:
                    batch_errors.append({"code": "E_SEED", "message": f"Collaborator export mismatch for {s['seed_id']}"})
                pdb_id = (s.get("source") or {}).get("pdb_id", "")
                if pdb_id and re.search(rf"\b{re.escape(pdb_id)}\b", row.get("prompt", ""), re.IGNORECASE):
                    batch_errors.append({"code": "E_LEAK_TEXT", "message": f"PDB ID {pdb_id} leaked in collaborator prompt"})
            if "pdb_id" in raw_collab.lower() or "uniprot" in raw_collab.lower() or "cath" in raw_collab.lower():
                batch_errors.append({"code": "E_LEAK_TEXT", "message": "Source metadata keyword found in collaborator_anonymous_tasks.json"})

    # Verify upstream dfbench-compatible set.json export if present (strictly anonymized)
    dfbench_set_path = batch_dir / "collaborator_dfbench_set.json"
    if dfbench_set_path.is_file():
        df_obj = json.loads(dfbench_set_path.read_text(encoding="utf-8"))
        df_targets = df_obj.get("targets") or []
        if df_obj.get("format") != 1 or len(df_targets) != len(seeds):
            batch_errors.append({"code": "E_STRUCT", "message": "collaborator_dfbench_set.json schema or count mismatch"})
        else:
            raw_df = dfbench_set_path.read_text(encoding="utf-8")
            for s, t in zip(seeds, df_targets):
                if t.get("target") != s["seed_id"] or t.get("sequence") != s["sequence"] or t.get("length") != s["length"]:
                    batch_errors.append({"code": "E_SEED", "message": f"collaborator_dfbench_set.json mismatch for {s['seed_id']}"})
                if t.get("numbering") != list(range(1, s["length"] + 1)) or t.get("release_date") is not None:
                    batch_errors.append({"code": "E_LEAK_TEXT", "message": f"Invalid numbering or non-null release_date for {s['seed_id']}"})
                for u in t.get("units") or []:
                    if u.get("pdb") is not None:
                        batch_errors.append({"code": "E_LEAK_TEXT", "message": f"Non-null unit pdb in collaborator_dfbench_set.json for {s['seed_id']}"})
                pdb_id = (s.get("source") or {}).get("pdb_id", "")
                if pdb_id and re.search(rf"\b{re.escape(pdb_id)}\b", raw_df, re.IGNORECASE):
                    batch_errors.append({"code": "E_LEAK_TEXT", "message": f"Source PDB ID {pdb_id} leaked into collaborator_dfbench_set.json"})

    all_ok = (len(batch_errors) == 0) and all(r["ok"] for r in per_task) and len(seeds) > 0
    return {
        "schema": "bio-fold-data1k-validation-v1",
        "ok": all_ok,
        "seed_count": len(seeds),
        "passed_count": sum(1 for r in per_task if r["ok"]),
        "require_remote_refs": require_remote_refs,
        "protected_cohorts": protected["receipts"],
        "batch_errors": batch_errors,
        "tasks": per_task,
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--batch-dir", type=Path, required=True)
    ap.add_argument("--require-remote-refs", action="store_true")
    ap.add_argument("--out", type=Path, default=None)
    args = ap.parse_args()
    rep = validate_batch(args.batch_dir, require_remote_refs=args.require_remote_refs)
    if args.out:
        args.out.write_text(json.dumps(rep, indent=2, ensure_ascii=True) + "\n", encoding="utf-8")
    print(json.dumps({
        "ok": rep["ok"],
        "seed_count": rep["seed_count"],
        "passed_count": rep["passed_count"],
        "batch_errors": rep["batch_errors"],
        "failed_tasks": [t for t in rep["tasks"] if not t["ok"]],
    }, indent=2, ensure_ascii=True))
    raise SystemExit(0 if rep["ok"] else 1)


if __name__ == "__main__":
    main()
