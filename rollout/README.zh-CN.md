# Benchmark 对齐 Rollout 指南（`rollout/`）

合作者直接按照 **Dream-Folding-Bench 官方仓库**的 Docker 构建流程使用官方 `closed-book` 环境即可，**无需依赖任何内部私有镜像**。

---

## 一、构建官方 Dream-Folding-Bench Docker 镜像与环境预检

按照官方仓库 [google-research/dream-folding-bench](https://github.com/google-research/dream-folding-bench)（固定 commit `9155eb6b33553d38b9bc377331c68e477ec54b61`，版本 `1.0.0`）的官方构建脚本一键构建：

```bash
git clone -c core.autocrlf=false https://github.com/google-research/dream-folding-bench.git
cd dream-folding-bench
git switch --detach 9155eb6b33553d38b9bc377331c68e477ec54b61
docker/build.sh          # 构建 dream-folding-bench:1.0.0 与 dream-folding-bench-session:1.0.0
docker/check_image.sh    # 可选：官方镜像完整性自检
./dfb --docker doctor    # 必检：确认宿主机支持 Landlock v6（Linux 内核 >= 6.12）
./dfb --docker providers # 必检：确认 Vertex AI / Gemini API / 自定义代理凭据就绪
```

> - `closed-book` 模式**不需要**下载 PDB 镜像或序列数据库，构建完成即可直接跑题。
> - **低内核兜底**：若 `./dfb --docker doctor` 提示 Linux 内核 `< 6.12`，请换用 `>= 6.12` 宿主机，或改用下方 **方式三（`rollout_openai.py`）**，其基于同一官方 `dream-folding-bench-session:1.0.0` 镜像且不依赖 Landlock v6。

---

## 二、推荐方式：直接使用官方 `./dfb --docker` 跑 `gemini-cli-skills`（已接 `Protein-Folding-Skills`）+ `gemini-4-neon` (`XHIGH`)

指定配置（除 Provider 按合作者实际可用资源选择外，其余全部对齐官方 `Dream-Folding-Bench` 默认配置）：
- **Harness + Skill（`-a`）**：`/path/to/Protein-Folding-Tasks/rollout/gemini-cli-skills/agent.json`（预集成 [purpyviolet/Protein-Folding-Skills](https://github.com/purpyviolet/Protein-Folding-Skills) 三模块至 `{PRIVATE}/home/.gemini/GEMINI.md`，并配置 `PYTHONPATH=/opt/dfb/evaluators/openmm`，详情见 [gemini-cli-skills/README.zh-CN.md](gemini-cli-skills/README.zh-CN.md)）
- **模型（`-m`）**：按手头资源选择：
  - **Vertex AI（官方论文验证路径，优先）**：`vertex/gemini-4-neon`（`gcloud auth application-default login` + `GOOGLE_CLOUD_PROJECT`）
  - **Gemini API Key**：`google/gemini-4-neon`（`export GEMINI_API_KEY=...`）
  - **自定义代理/中转**：通过 `DFB_PROVIDERS` 配置（见官方 `docs/models.md`）
- **推理强度与官方参数**：`--effort XHIGH --setting closed-book --evaluator geometry,physics --minutes 180 --isolation sandbox -n 24 --start-gap 30`（每题 1 核，保留完整轨迹不加 `--prune-mb`）

本仓库每个批次的 `agent_inputs/set.json` 与官方 `dfbench/datasets.py` 完全同构，按官方 `datasets/README.md` 规范放入一个目录即可直接运行（官方框架自动将 `references/` 隔离在考官侧，答题会话不可见）：

```bash
# 以第二批 batch200_v1 为例（跑第一批只需替换为 batch50_v1）
mkdir -p /path/to/dfb_datasets/batch200_v1
cp /path/to/Protein-Folding-Tasks/batches/batch200_v1/agent_inputs/set.json /path/to/dfb_datasets/batch200_v1/set.json
cp -r /path/to/Protein-Folding-Tasks/batches/batch200_v1/examiner_only/references /path/to/dfb_datasets/batch200_v1/references

# 0) 免费校验 agent.json 与容器启动（预期 problems: none）
SKILL_AGENT=/path/to/Protein-Folding-Tasks/rollout/gemini-cli-skills/agent.json
./dfb --docker agents "$SKILL_AGENT"
./dfb --docker doctor -a "$SKILL_AGENT"

# 1) 1 题零费用烟测（验证 Docker + 数据集 + 自动评分）
./dfb --docker run -a baseline-extended -m none -d /path/to/dfb_datasets/batch200_v1 --setting closed-book --targets DF1K-B051 --minutes 1

# 2) 1 题真实模型 + Skill 烟测（确认凭据 + GEMINI.md Skill 加载 + OpenMM；API Key 用户把 vertex/ 改为 google/）
./dfb --docker run \
  -a "$SKILL_AGENT" \
  -m vertex/gemini-4-neon \
  --effort XHIGH \
  -d /path/to/dfb_datasets/batch200_v1 \
  --setting closed-book \
  --evaluator geometry,physics \
  --targets DF1K-B051 \
  --minutes 15

# 3) 正式全量闭卷 Rollout（-n 按机器核数与配额调整，中断后重跑同一命令自动断点续跑）
./dfb --docker run \
  -a "$SKILL_AGENT" \
  -m vertex/gemini-4-neon \
  --effort XHIGH \
  -d /path/to/dfb_datasets/batch200_v1 \
  --setting closed-book \
  --evaluator geometry,physics \
  --minutes 180 \
  -n 24 --start-gap 30
```

> **重要提醒**：跑 `./dfb --docker` 时请直接用上面的命令行 `-d /path/to/dfb_datasets/...`，**不要传 `-c rollout/gemini_neon_xhigh.toml`**（`dfbench/docker.py` 只会自动挂载命令行参数里的路径，不会挂载 `.toml` 内部写的外部 `dataset` 目录；`rollout/gemini_neon_xhigh.toml` 仅用于宿主机原生 `./dfb run -c`）。运行结果（完整轨迹、`model.pdb`、官方评分 `units.jsonl`）均自动落盘至 `dream-folding-bench/runs/<run_name>/`。

---

## 三、备选方式 A：使用内置 OpenAI 兼容 Rollout 驱动（vLLM / OpenAI / Gemini / DeepSeek 等）

若需要直接对接本地 vLLM 或自定义 `/v1/chat/completions` 接口，本目录提供**零第三方依赖（仅 Python 标准库 + Docker）**的闭卷 Rollout 驱动，默认直接使用官方会话镜像 `dream-folding-bench-session:1.0.0`（自动定位镜像内的 `/opt/dfb/session-python/bin/python` 与 `/opt/dfb/evaluators/openmm`）。

1. **先做无害夹具自检（0 GPU / 0 模型调用）**：
   ```bash
   python3 rollout/check_env.py --core 24
   ```
   预期输出 `"ok": true`、`"bio_absent": true`、`"openmm_cpu_threads1_ok": true`、`"child_ok": true`。

2. **启动闭卷 Rollout（支持 `--shard K/N` 多核分片并行）**：
   ```bash
   # 示例：4 路并发分片，每路绑定一个独占 CPU 核（以第二批 batch200_v1 为例；第一批改 batch50_v1）
   python3 rollout/rollout_openai.py \
     --tasks batches/batch200_v1/agent_inputs/tasks.json \
     --out-dir /path/to/rollout_out_batch200 \
     --base-url http://127.0.0.1:8000/v1 \
     --api-key EMPTY \
     --model <model_name> \
     --core 16 \
     --shard 0/4 \
     --max-tokens 16384
   ```

- **如需对比 Skill 增益（`native` vs `skill`）**：追加 `--skill-file path/to/SKILL.md`（可多次传参按顺序拼接多个 Skill 模块），输出到全新的 `--out-dir`。
- **落盘结构**：
  - `<out_dir>/runs/<task_id>/`：完整多轮轨迹（`messages.jsonl`、`requests.jsonl`、`action_XXX.py`、`result_XXX.json`、`candidate_XXX.pdb`、`events.jsonl`、`manifest.json`、`artifacts/model.pdb`、`summary.json`），可直接用于后续 SFT / RL / OPD 轨迹蒸馏；
  - `<out_dir>/submissions/<task_id>/model.pdb`：自动归集的最终提交结构；
  - `<out_dir>/pending.txt`：若发生网络中断或 `tool_result_unknown` 缺口，自动记录题号（保留 `pending`，不补零、不覆盖首试）。

---

## 四、备选方式 B：接入你自己的 Agent CLI / Harness

直接复用 `rollout/docker_runner.py` 中的 `ContainerSession`，即可在官方 `dream-folding-bench-session:1.0.0` 容器内复用相同的离线硬限、子进程监管协议（`supervised-python-children-v1`）与落盘契约：

```python
from pathlib import Path
from rollout.docker_runner import ContainerSession

sess = ContainerSession(Path("/tmp/run_DF1K-B051"), task_id="DF1K-B051", sequence=seq, cpu_core=24)
sess.start()
res = sess.execute_python(code)   # 返回 returncode, stdout, stderr, child_supervision, candidate_sha256
receipt = sess.finish()           # 回收 /work 至 artifacts/ 并停止销毁容器
```

---

## 五、跑完后在考官端独立评分（方式三 / 方式四）

> 使用方式三/四时，严禁在答题容器或 Agent 可读目录中存放 `examiner_only/`！跑完后再在独立考官环境执行（以第二批 `batch200_v1` 为例；第一批对应 `grade_batch50.py`）：

```bash
bash /path/to/examiner_only/upstream_scorer/dfbench/scoring/build.sh
python3 /path/to/examiner_only/grade_batch200.py --self-check
python3 /path/to/examiner_only/grade_batch200.py \
  --submissions-dir /path/to/rollout_out_batch200/submissions \
  --pending-list /path/to/rollout_out_batch200/pending.txt \
  --out-dir /path/to/grading_out_batch200
```
