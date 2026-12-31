# Protein-Folding-Tasks

Closed-book biological protein folding tasks, benchmark-aligned offline rollout harness, and independent official examiner scoring toolkit — aligned with the **Dream-Folding-Bench** (`closed-book`) execution and scoring contract for trajectory collection, SFT, RL, and distillation.

> **Chinese documentation**: see [README.zh-CN.md](README.zh-CN.md).

## Available Batches

| Batch | Directory | Task IDs | Count | Fold Distribution | Length Distribution |
| :--- | :--- | :---: | :---: | :--- | :--- |
| **Batch 1** | `batches/batch50_v1/` | `DF1K-B001` – `DF1K-B050` | **50** | `α/β` 12 · `multi-domain` 12 · `all-β` 11 · `α+β` 9 · `all-α` 6 | `S` 11 · `M` 15 · `L` 15 · `XL` 9 (`116–713 aa`) |
| **Batch 2** | `batches/batch200_v1/` | `DF1K-B051` – `DF1K-B250` | **200** | `α/β` 50 · `multi-domain` 46 · `all-β` 44 · `α+β` 36 · `all-α` 24 | `S` 44 · `M` 56 · `L` 64 · `XL` 36 (`112–760 aa`) |

*(All batches are strictly non-overlapping across batches and deduplicated against CASP16 53 targets + historical controls.)*

## Standard Rollout Target (Model, Harness, Skills & Official Settings)

Two skill-enabled official Dream-Folding-Bench harnesses are provided (both pre-wired with [purpyviolet/Protein-Folding-Skills](https://github.com/purpyviolet/Protein-Folding-Skills) `5fe7bae` + `PYTHONPATH=/opt/dfb/evaluators/openmm`):
- **Antigravity CLI (default for Antigravity-aligned trajectory collection)**: `rollout/antigravity-skills/agent.json` (`agy 1.5.18`, 5 native tools `read_file / write_file / edit_file / run_command / manage_task`, async background wakeup, Skills embedded in `solo.md`, requires `docker/build.sh --agents antigravity`, `--isolation container`, lowercase `--effort xhigh`)
- **Gemini CLI (paper baseline harness)**: `rollout/gemini-cli-skills/agent.json` (`gemini-cli 0.71.1`, Skills in `GEMINI.md`, `--isolation sandbox`, `--effort XHIGH`)
- **Model (`-m`)**: `gemini-4-neon` with your provider (`vertex/gemini-4-neon`, `google/gemini-4-neon`, or custom `DFB_PROVIDERS` e.g. `mr/gemini-4-neon` with `apis: ["gemini"]`)
- **Official Benchmark Settings (pass all explicitly on CLI)**: `--setting closed-book --evaluator geometry,physics --minutes 180 --rerun paper -k 1 -n 12 --start-gap 30` (1 physical CPU core per session; **do NOT set `--prune-mb`** so full traces + workspaces stay intact)
- **Rollout Order**: **Start with `DF1K-B001` comparison, then Batch 1 (`batch50_v1`, 50 tasks `DF1K-B001`–`DF1K-B050`) first.** Verify 50/50 complete trajectories with `rollout/verify_dfb_run.py` before launching Batch 2 (`batch200_v1`).

## Repository Layout

```text
Protein-Folding-Tasks/
├── batches/
│   ├── batch50_v1/                # Batch 1 (RUN FIRST): 50 tasks (DF1K-B001..DF1K-B050)
│   │   ├── agent_inputs/          # Strictly anonymous closed-book inputs (ONLY directory visible to agents)
│   │   └── examiner_only/         # Examiner-side scoring scripts, pinned upstream scorer & 50 references
│   └── batch200_v1/               # Batch 2 (after Batch 1 verified): 200 tasks (DF1K-B051..DF1K-B250)
│       ├── agent_inputs/          # Strictly anonymous closed-book inputs (set.json, tasks.json/.jsonl, prompt.txt)
│       └── examiner_only/         # Examiner-side scoring scripts (grade_batch200.py), pinned scorer & 200 references
├── rollout/                       # Rollout configs, skill-enabled agent.json bundles, prep/audit scripts & fallback driver
│   ├── README.zh-CN.md
│   ├── prepare_dfb_dataset.py     # Verifies SHA256SUMS, builds dataset dir & prints exact machine-specific commands
│   ├── verify_dfb_run.py          # Audits complete trajectory files (supports both antigravity solo.md & gemini-cli GEMINI.md)
│   ├── antigravity-skills/        # Official Antigravity CLI (agy 1.5.18) pre-wired with Protein-Folding-Skills
│   │   ├── agent.json             # Pass to `./dfb --docker run -a .../rollout/antigravity-skills/agent.json --isolation container --effort xhigh`
│   │   ├── stream.py              # Verbatim upstream Dream-Folding-Bench 9155eb6b antigravity stream parser
│   │   ├── skills_antigravity_dfb.md
│   │   └── README.zh-CN.md
│   ├── gemini-cli-skills/         # Official gemini-cli (0.71.1) pre-wired with Protein-Folding-Skills
│   │   ├── agent.json             # Pass to `./dfb --docker run -a .../rollout/gemini-cli-skills/agent.json --isolation sandbox --effort XHIGH`
│   │   ├── skills_official_dfb.md # Readable 3-module skill bundle embedded in agent.json
│   │   └── README.zh-CN.md
│   ├── gemini_neon_xhigh.toml     # Native host `./dfb run -c` job config (NOT for `--docker` with external dataset)
│   ├── check_env.py               # Harmless official Docker + OpenMM CPU Threads=1 + child-supervision fixture check
│   ├── docker_runner.py           # Restricted offline container lifecycle using dream-folding-bench-session:1.0.0
│   ├── rollout_openai.py          # Optional fallback OpenAI-compatible rollout driver (low-kernel hosts / vLLM)
│   └── harness_child_*.py         # Pinned supervised-python-children-v1 container protocol
└── pipeline/                      # 3-stage decoupled curation & fail-closed validation pipeline (for scaling to 1,000+ tasks)
```

## Quick Start (Official Dream-Folding-Bench Closed-Book Environment)

### 1. Build the official Dream-Folding-Bench Docker images

Follow the official [google-research/dream-folding-bench](https://github.com/google-research/dream-folding-bench) Docker build workflow (pinned commit `9155eb6b33553d38b9bc377331c68e477ec54b61`, version `1.0.0`):

```bash
git clone -c core.autocrlf=false https://github.com/google-research/dream-folding-bench.git
cd dream-folding-bench
git switch --detach 9155eb6b33553d38b9bc377331c68e477ec54b61
docker/build.sh --agents antigravity  # builds dream-folding-bench:1.0.0 and dream-folding-bench-session:1.0.0 with agy 1.5.18
docker/check_image.sh                 # optional official self-check
./dfb --docker doctor --isolation container  # check host readiness (official sandbox requires Linux kernel >= 6.12 / Landlock v6)
./dfb --docker providers              # verify your Vertex AI / Gemini API / custom provider credentials
```

*(Closed-book mode requires **no** PDB mirror or sequence databases. If `./dfb --docker doctor` reports Linux kernel < 6.12, either run on a Linux >= 6.12 host or use Option 2B below, which runs on any Linux Docker host.)*

### 2A. Recommended: Run `DF1K-B001` comparison & Batch 1 (`batch50_v1`) with `antigravity-skills` (`agy`) + `gemini-4-neon` (`xhigh`)

Run the zero-dependency helper script first — it verifies `SHA256SUMS.txt`, builds the dataset directory, and prints exact commands with **your machine's absolute paths and all explicit CLI flags** (pass `--harness gemini-cli` if running the Gemini CLI baseline):

```bash
# In the Protein-Folding-Tasks checkout (set --provider mr / vertex / google to match your credentials)
python3 rollout/prepare_dfb_dataset.py --batch batch50_v1 --harness antigravity --out-dir ~/dfb_datasets/batch50_v1 --provider mr
```

Then run the printed commands from your `dream-folding-bench` checkout (if host `python3` is `< 3.11`, prefix with `DFB_PYTHON=/path/to/python3.11+`):

```bash
SKILL_AGENT=/path/to/Protein-Folding-Tasks/rollout/antigravity-skills/agent.json
DATASET_DIR=~/dfb_datasets/batch50_v1
RUNS_DIR=~/dfb_datasets/batch50_v1_runs

# 0) Verify skill agent.json & container readiness (0 API cost)
./dfb --docker agents "$SKILL_AGENT"
./dfb --docker doctor -a "$SKILL_AGENT" --isolation container

# 1) 1-target zero-cost pipeline smoke test
./dfb --docker run -a baseline-extended -m none -d "$DATASET_DIR" -o "$RUNS_DIR" --name batch50_baseline_smoke_container --setting closed-book --isolation container --targets DF1K-B001 --minutes 1

# 2) DF1K-B001 180-min full comparison (Antigravity CLI + Protein-Folding-Skills; lowercase --effort xhigh)
./dfb --docker run   -a "$SKILL_AGENT" -m mr/gemini-4-neon --effort xhigh   -d "$DATASET_DIR" -o "$RUNS_DIR" --name batch50_v1_DF1K-B001_180m_antigravity_xhigh_skills   --setting closed-book --evaluator geometry,physics --isolation container   --rerun paper -k 1 --targets DF1K-B001 --minutes 180

python3 /path/to/Protein-Folding-Tasks/rollout/verify_dfb_run.py   --batch batch50_v1 --run-dir "$RUNS_DIR/batch50_v1_DF1K-B001_180m_antigravity_xhigh_skills" --targets DF1K-B001

# 3) Full 50-task closed-book rollout (ALL official settings explicit; NO --prune-mb so full trajectories stay intact)
./dfb --docker run   -a "$SKILL_AGENT" -m mr/gemini-4-neon --effort xhigh   -d "$DATASET_DIR" -o "$RUNS_DIR" --name batch50_v1_antigravity_xhigh_skills   --setting closed-book --evaluator geometry,physics --isolation container   --rerun paper -k 1 --minutes 180 -n 12 --start-gap 30

# 4) Verify 50/50 complete trajectories BEFORE moving on to Batch 2 (batch200_v1)
python3 /path/to/Protein-Folding-Tasks/rollout/verify_dfb_run.py   --batch batch50_v1 --run-dir "$RUNS_DIR/batch50_v1_antigravity_xhigh_skills"
```

> **Important notes for `./dfb --docker`**:
> - Pass `-d <DATASET_DIR>` and `-o <RUNS_DIR>` explicitly on the CLI (do **not** use `-c rollout/gemini_neon_xhigh.toml` with `--docker`, because `dfbench/docker.py` only auto-mounts paths passed on the CLI; `rollout/gemini_neon_xhigh.toml` is for native host `./dfb run -c` only).
> - Every target's **complete trajectory** is preserved under `$RUNS_DIR/<run_name>/`: `sessions/tNNN.trace/{raw.jsonl, events.jsonl, network.log, result.json, models/, evaluations/}`, `sessions/tNNN/` (full workspace including `core.py`/`model.pdb`), `sessions/tNNN.private/home/.gemini/GEMINI.md`, `targets.json`, `run.json`, and official scores in `units.jsonl`. Re-running the same command resumes unfinished targets automatically.
> - Once Batch 1 (`batch50_v1`) passes `verify_dfb_run.py` cleanly, repeat with `--batch batch200_v1`.

### 2B. Alternative: Run via `rollout/` for custom OpenAI-compatible / vLLM endpoints

If you serve a custom OpenAI-compatible endpoint (e.g., vLLM), `rollout/` reuses the exact official session image `dream-folding-bench-session:1.0.0` built in Step 1. **Move `examiner_only/` outside the agent workspace before running**:

```bash
# Verify official session image + OpenMM CPU Threads=1 (0 GPU, 0 API)
python3 rollout/check_env.py --core 16

# Run closed-book rollouts (replace batch200_v1 with batch50_v1 for Batch 1)
python3 rollout/rollout_openai.py   --tasks batches/batch200_v1/agent_inputs/tasks.json   --out-dir /path/to/rollout_out_batch200   --base-url http://127.0.0.1:8000/v1   --api-key EMPTY   --model <your-model>   --core 16 --shard 0/4
```

### 3. Standalone examiner-side grading (for Option 2B or external submissions)

```bash
bash batches/batch200_v1/examiner_only/upstream_scorer/dfbench/scoring/build.sh
python3 batches/batch200_v1/examiner_only/grade_batch200.py --self-check
python3 batches/batch200_v1/examiner_only/grade_batch200.py   --submissions-dir /path/to/rollout_out_batch200/submissions   --pending-list /path/to/rollout_out_batch200/pending.txt   --out-dir /path/to/grading_out_batch200
```

## Benchmark Alignment & Integrity
- **Exact prompt & schema parity**: `agent_inputs/set.json` follows official `dfbench/datasets.py` (`format: 1`), and `agent_inputs/tasks.json` matches the verbatim closed-book `Dream-Folding-Bench` prompt template byte-for-byte.
- **Official closed-book container environment**: built directly from [google-research/dream-folding-bench](https://github.com/google-research/dream-folding-bench) (`docker/build.sh` → `dream-folding-bench:1.0.0` & `dream-folding-bench-session:1.0.0`), offline (`--network none`), 1 CPU core, no pretrained neural folding networks or external sequence/structure databases.
- **Non-redundant benign tasks**: high-resolution X-ray crystal structures from RCSB PDB (30% sequence-identity clustered, 0 mutations, 0 missing heavy atoms, strict benign screening, zero overlap across batches or against CASP16 53 targets + historical controls).
