# Benchmark 对齐 Rollout 指南（`rollout/`）

本目录提供一套**零第三方依赖（仅 Python 标准库 + Docker）**、与 `Dream-Folding-Bench` 协议完全一致的闭卷 Rollout 参考实现，便于合作者在任意 Linux Docker 节点上直接跑通 50 题（及后续 1,000 题）并输出可直接交给考官端评分的目录结构。

---

## 一、环境与镜像核验（0 GPU / 0 模型调用）

1. 确认 Docker 镜像与固定 ID 一致：
   - 镜像：`dfb-pilot:20261210-clean-v1`
   - 镜像 ID：`sha256:01b1d55c32300bfb20d66f725a0befa2ed37c5c12eff95fd20af640b873e8a80`
2. 选一个独占空闲逻辑核（如 `CORE=24`）运行无害夹具自检，验证离线容器限制、OpenMM CPU `Threads=1`、`harness_run_python` 监管子进程与 `/work/model.pdb` 回收：
   ```bash
   python3 rollout/check_env.py --core 24
   ```
   预期输出 `"ok": true`、`"bio_absent": true`、`"openmm_cpu_threads1_ok": true`、`"child_ok": true`。

---

## 二、方式 A：直接使用内置 OpenAI 兼容 Rollout 驱动（支持 vLLM / OpenAI / Gemini / DeepSeek 等）

单卡/单核启动（支持 `--shard K/N` 多核并行分片）：

```bash
# 示例：4 路并发分片，每路绑定一个独占 CPU 核（如 16, 17, 18, 19）
python3 rollout/rollout_openai.py \
  --tasks batches/batch50_v1/agent_inputs/tasks.json \
  --out-dir /path/to/rollout_out \
  --base-url http://127.0.0.1:8000/v1 \
  --api-key EMPTY \
  --model Qwen4-35B-A3B \
  --core 16 \
  --shard 0/4 \
  --max-tokens 16384
```

- **如需对比 Skill 增益（`native` vs `skill`）**：只需追加 `--skill-file path/to/SKILL.md`（可多次传参按顺序拼接多个 Skill 模块），输出到全新的 `--out-dir`。
- **落盘结构**：
  - `<out_dir>/runs/<task_id>/`：完整多轮轨迹（`messages.jsonl`、`requests.jsonl`、`action_XXX.py`、`result_XXX.json`、`candidate_XXX.pdb`、`events.jsonl`、`manifest.json`、`artifacts/model.pdb`、`summary.json`），可直接用于后续 SFT / RL / OPD 轨迹蒸馏；
  - `<out_dir>/submissions/<task_id>/model.pdb`：自动归集的最终提交结构；
  - `<out_dir>/pending.txt`：若发生网络中断或 `tool_result_unknown` 缺口，自动记录题号（保留 `pending`，不补零、不覆盖首试）。

---

## 三、方式 B：接入你自己的 Agent CLI / Harness（如 Codex CLI / Claude Code / 自定义调度器）

只需复用 `rollout/docker_runner.py` 中的 `ContainerSession`，即可保证容器硬限、子进程监管协议（`supervised-python-children-v1`）与落盘契约 100% 一致：

```python
from pathlib import Path
from rollout.docker_runner import ContainerSession

sess = ContainerSession(Path("/tmp/run_DF1K-B001"), task_id="DF1K-B001", sequence=seq, cpu_core=24)
sess.start()
res = sess.execute_python(code)   # 返回 returncode, stdout, stderr, child_supervision, candidate_sha256
receipt = sess.finish()           # 回收 /work 至 artifacts/ 并停止销毁容器
```

---

## 四、跑完后在考官端独立评分

> 严禁在答题容器或 Agent 可读目录中存放 `examiner_only/`！跑完后再在独立考官环境执行：

```bash
bash /path/to/examiner_only/upstream_scorer/dfbench/scoring/build.sh
python3 /path/to/examiner_only/grade_batch50.py --self-check
python3 /path/to/examiner_only/grade_batch50.py \
  --submissions-dir /path/to/rollout_out/submissions \
  --pending-list /path/to/rollout_out/pending.txt \
  --out-dir /path/to/grading_out
```
