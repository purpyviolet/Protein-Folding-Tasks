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

- **Harness (`-a`)**: `/path/to/Protein-Folding-Tasks/rollout/gemini-cli-skills/agent.json` — official `gemini-cli` (built into `dream-folding-bench:1.0.0`) pre-wired with [purpyviolet/Protein-Folding-Skills](https://github.com/purpyviolet/Protein-Folding-Skills) (`5fe7bae`, 3 modules injected into `{PRIVATE}/home/.gemini/GEMINI.md` + `PYTHONPATH=/opt/dfb/evaluators/openmm`). *(Use `-a gemini-cli` if you also want a no-skill baseline.)*
- **Model (`-m`)**: `gemini-4-neon` — pick the provider matching your credentials:
  - **Vertex AI (paper-verified primary path)**: `vertex/gemini-4-neon` (`gcloud auth application-default login` + `GOOGLE_CLOUD_PROJECT`)
  - **Gemini API Key**: `google/gemini-4-neon` (`GEMINI_API_KEY`)
  - **Custom proxy / gateway**: configure `DFB_PROVIDERS` per upstream `docs/models.md`
- **Reasoning Effort (`--effort`)**: `XHIGH`
- **Official Benchmark Settings**: `--setting closed-book --evaluator geometry,physics --minutes 180 --isolation sandbox -n 24 --start-gap 30` (1 physical CPU core per session; adjust `-n` to available cores/quota; keep full traces without `--prune-mb`; interrupted runs resume cleanly on re-run)

## Repository Layout

```text
Protein-Folding-Tasks/
├── batches/
│   ├── batch50_v1/                # Batch 1: 50 tasks (DF1K-B001..DF1K-B050)
│   │   ├── agent_inputs/          # Strictly anonymous closed-book inputs (ONLY directory visible to agents)
│   │   └── examiner_only/         # Examiner-side scoring scripts, pinned upstream scorer & 50 references
│   └── batch200_v1/               # Batch 2: 200 tasks (DF1K-B051..DF1K-B250)
│       ├── agent_inputs/          # Strictly anonymous closed-book inputs (set.json, tasks.json/.jsonl, prompt.txt)
│       └── examiner_only/         # Examiner-side scoring scripts (grade_batch200.py), pinned scorer & 200 references
├── rollout/                       # Rollout configs, skill-enabled agent.json & fallback OpenAI/vLLM driver
│   ├── README.zh-CN.md
│   ├── gemini-cli-skills/         # Official gemini-cli agent.json pre-wired with purpyviolet/Protein-Folding-Skills
│   │   ├── agent.json             # Pass to `./dfb --docker run -a .../rollout/gemini-cli-skills/agent.json`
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
docker/build.sh          # builds dream-folding-bench:1.0.0 and dream-folding-bench-session:1.0.0
docker/check_image.sh    # optional official self-check
./dfb --docker doctor    # check host readiness (official sandbox requires Linux kernel >= 6.12 / Landlock v6)
./dfb --docker providers # verify your Vertex AI / Gemini API / custom provider credentials
```

*(Closed-book mode requires **no** PDB mirror or sequence databases. If `./dfb --docker doctor` reports Linux kernel < 6.12, either run on a Linux >= 6.12 host or use Option 2B below, which runs on any Linux Docker host.)*

### 2A. Recommended: Run `gemini-cli-skills` (`Protein-Folding-Skills`) + `gemini-4-neon` (`XHIGH`) with official `./dfb --docker`

Each batch's `agent_inputs/set.json` matches the official `dfbench/datasets.py` schema. Assemble a standard dataset directory (the official harness keeps `references/` strictly on the examiner side and never exposes them to agent sessions):

```bash
# Example for Batch 2 (200 tasks); replace batch200_v1 with batch50_v1 for Batch 1
mkdir -p /path/to/dfb_datasets/batch200_v1
cp /path/to/Protein-Folding-Tasks/batches/batch200_v1/agent_inputs/set.json /path/to/dfb_datasets/batch200_v1/set.json
cp -r /path/to/Protein-Folding-Tasks/batches/batch200_v1/examiner_only/references /path/to/dfb_datasets/batch200_v1/references

# 0) Verify the skill-enabled agent description & container check (0 API cost)
SKILL_AGENT=/path/to/Protein-Folding-Tasks/rollout/gemini-cli-skills/agent.json
./dfb --docker agents "$SKILL_AGENT"
./dfb --docker doctor -a "$SKILL_AGENT"

# 1) 1-target zero-cost smoke test (verifies Docker + dataset + official scoring)
./dfb --docker run -a baseline-extended -m none -d /path/to/dfb_datasets/batch200_v1 --setting closed-book --targets DF1K-B051 --minutes 1

# 2) 1-target model + skill smoke test (verifies credentials + GEMINI.md skill loading + OpenMM + XHIGH)
#    Use `vertex/gemini-4-neon` (Vertex AI ADC, paper-verified) OR `google/gemini-4-neon` (GEMINI_API_KEY)
./dfb --docker run   -a "$SKILL_AGENT"   -m vertex/gemini-4-neon   --effort XHIGH   -d /path/to/dfb_datasets/batch200_v1   --setting closed-book   --evaluator geometry,physics   --targets DF1K-B051   --minutes 15

# 3) Full closed-book rollout with Protein-Folding-Skills (all remaining settings follow official Dream-Folding-Bench defaults)
./dfb --docker run   -a "$SKILL_AGENT"   -m vertex/gemini-4-neon   --effort XHIGH   -d /path/to/dfb_datasets/batch200_v1   --setting closed-book   --evaluator geometry,physics   --minutes 180   -n 24 --start-gap 30
```

> **Important notes for `./dfb --docker`**:
> - Pass `-d /path/to/dfb_datasets/<batch>` directly on the CLI (do **not** use `-c rollout/gemini_neon_xhigh.toml` with `--docker`, because `dfbench/docker.py` only auto-mounts paths passed on the CLI and does not mount `dataset` paths inside a `.toml` file; `rollout/gemini_neon_xhigh.toml` is for native host `./dfb run -c` only).
> - All full trajectories, `/work` artifacts, `model.pdb`, and automatic official scores (`units.jsonl`) are written to `runs/<run_name>/` inside your `dream-folding-bench` checkout. Re-running the same command resumes unfinished targets automatically.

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
