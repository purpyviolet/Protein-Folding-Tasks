# Protein-Folding-Tasks

Closed-book biological protein folding tasks, benchmark-aligned offline rollout harness, and independent official examiner scoring toolkit — aligned with the **Dream-Folding-Bench** execution and scoring contract for trajectory collection, SFT, RL, and distillation.

> **Chinese documentation**: see [README.zh-CN.md](README.zh-CN.md).

## Repository Layout

```text
Protein-Folding-Tasks/
├── batches/
│   └── batch50_v1/
│       ├── agent_inputs/          # Strictly anonymous closed-book inputs (ONLY directory visible to agents)
│       │   ├── set.json           # Upstream Dream-Folding-Bench schema (pdb=null, release_date=null)
│       │   ├── tasks.json         # 50 pre-rendered verbatim closed-book prompts
│       │   ├── tasks.jsonl
│       │   ├── prompt.txt
│       │   └── manifest.json
│       └── examiner_only/         # Examiner-side scoring scripts, pinned upstream scorer & references (isolate before running!)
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
3. **Run closed-book rollouts** (OpenAI-compatible endpoint such as vLLM):
   ```bash
   python3 rollout/rollout_openai.py      --tasks batches/batch50_v1/agent_inputs/tasks.json      --out-dir /path/to/rollout_out      --base-url http://127.0.0.1:8000/v1      --api-key EMPTY      --model <your-model>      --core 16 --shard 0/4
   ```
4. **Grade independently on examiner side**:
   ```bash
   bash batches/batch50_v1/examiner_only/upstream_scorer/dfbench/scoring/build.sh
   python3 batches/batch50_v1/examiner_only/grade_batch50.py --self-check
   python3 batches/batch50_v1/examiner_only/grade_batch50.py      --submissions-dir /path/to/rollout_out/submissions      --pending-list /path/to/rollout_out/pending.txt      --out-dir /path/to/grading_out
   ```

## Benchmark Alignment & Integrity
- **Exact prompt parity**: `agent_inputs/tasks.json` matches the verbatim closed-book `Dream-Folding-Bench` prompt template (`50 / 50` byte-for-byte).
- **Exact container limits**: `dfb-pilot:20261210-clean-v1`, `--network none`, `--read-only`, `--cap-drop ALL`, `--user 65534:65534`, `1 CPU`, `2 GiB RAM`, `64 pids`, `120s/step`, `supervised-python-children-v1`.
- **Non-redundant benign tasks**: 50 high-resolution X-ray crystal structures from RCSB PDB (30% sequence-identity clustered, 0 mutations, 0 missing heavy atoms, strict benign screening, zero overlap against CASP16 53 targets + historical controls).
- **Distribution**: `alpha/beta` 12 (24%), `multi-domain` 12 (24%), `all-beta` 11 (22%), `alpha+beta` 9 (18%), `all-alpha` 6 (12%); lengths `116–713 aa` (`S` 11 / `M` 15 / `L` 15 / `XL` 9).
