# Protein-Folding-Tasks

Closed-book biological protein folding tasks, benchmark-aligned offline rollout harness, and independent official examiner scoring toolkit — aligned with the **Dream-Folding-Bench** execution and scoring contract for trajectory collection, SFT, RL, and distillation.

> **Chinese documentation**: see [README.zh-CN.md](README.zh-CN.md).

## Available Batches

| Batch | Directory | Task IDs | Count | Fold Distribution | Length Distribution |
| :--- | :--- | :---: | :---: | :--- | :--- |
| **Batch 1** | `batches/batch50_v1/` | `DF1K-B001` – `DF1K-B050` | **50** | `α/β` 12 · `multi-domain` 12 · `all-β` 11 · `α+β` 9 · `all-α` 6 | `S` 11 · `M` 15 · `L` 15 · `XL` 9 (`116–713 aa`) |
| **Batch 2** | `batches/batch200_v1/` | `DF1K-B051` – `DF1K-B250` | **200** | `α/β` 50 · `multi-domain` 46 · `all-β` 44 · `α+β` 36 · `all-α` 24 | `S` 44 · `M` 56 · `L` 64 · `XL` 36 (`112–760 aa`) |

*(All batches are strictly non-overlapping across batches and deduplicated against CASP16 53 targets + historical controls.)*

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
├── rollout/                       # Zero-dependency Dream-Folding-Bench offline Docker rollout toolkit
│   ├── README.zh-CN.md
│   ├── check_env.py               # Harmless Docker + OpenMM CPU Threads=1 + child-supervision fixture check
│   ├── docker_runner.py           # Exact restricted container lifecycle (1 CPU, 2 GiB, 64 pids, 120s/step, --network none)
│   ├── rollout_openai.py          # OpenAI-compatible /v1/chat/completions rollout driver (vLLM / API / sharded)
│   └── harness_child_*.py         # Pinned supervised-python-children-v1 container protocol
└── pipeline/                      # 3-stage decoupled curation & fail-closed validation pipeline (for scaling to 1,000+ tasks)
```

## Quick Start

1. **Isolate `examiner_only/` before running any model** (move it outside the agent workspace / container mount).
2. **Verify Docker environment** (0 GPU, 0 API calls):
   ```bash
   python3 rollout/check_env.py --core 16
   ```
3. **Run closed-book rollouts** (replace `batch200_v1` with `batch50_v1` for Batch 1):
   ```bash
   python3 rollout/rollout_openai.py      --tasks batches/batch200_v1/agent_inputs/tasks.json      --out-dir /path/to/rollout_out_batch200      --base-url http://127.0.0.1:8000/v1      --api-key EMPTY      --model <your-model>      --core 16 --shard 0/4
   ```
4. **Grade independently on examiner side**:
   ```bash
   bash batches/batch200_v1/examiner_only/upstream_scorer/dfbench/scoring/build.sh
   python3 batches/batch200_v1/examiner_only/grade_batch200.py --self-check
   python3 batches/batch200_v1/examiner_only/grade_batch200.py      --submissions-dir /path/to/rollout_out_batch200/submissions      --pending-list /path/to/rollout_out_batch200/pending.txt      --out-dir /path/to/grading_out_batch200
   ```

## Benchmark Alignment & Integrity
- **Exact prompt parity**: every task prompt in `agent_inputs/tasks.json` matches the verbatim closed-book `Dream-Folding-Bench` prompt template byte-for-byte.
- **Exact container limits**: `dfb-pilot:20261210-clean-v1`, `--network none`, `--read-only`, `--cap-drop ALL`, `--user 65534:65534`, `1 CPU`, `2 GiB RAM`, `64 pids`, `120s/step`, `supervised-python-children-v1`.
- **Non-redundant benign tasks**: high-resolution X-ray crystal structures from RCSB PDB (30% sequence-identity clustered, 0 mutations, 0 missing heavy atoms, strict benign screening, zero overlap across batches or against CASP16 53 targets + historical controls).
