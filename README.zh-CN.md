# Protein-Folding-Tasks

与 **Dream-Folding-Bench** 执行协议及评分合同完全对齐的**生物蛋白质闭卷折叠题库、离线沙箱 Rollout 框架与独立考官评分工具**（面向大模型采轨迹与小模型 SFT / RL / OPD 蒸馏训练）。

> **English documentation**: see [README.md](README.md).

---

## 一、已发布批次总览（各批次独立存放、全局连续编号且严格去重）

| 批次 | 目录 | 题号范围 | 题量 | 折叠大类配比 | 长度分桶与范围 |
| :--- | :--- | :---: | :---: | :--- | :--- |
| **第一批** | `batches/batch50_v1/` | `DF1K-B001` – `DF1K-B050` | **50 题** | `α/β` 12 · `multi-domain` 12 · `all-β` 11 · `α+β` 9 · `all-α` 6 | `S` 11 · `M` 15 · `L` 15 · `XL` 9（`116–713 aa`） |
| **第二批** | `batches/batch200_v1/` | `DF1K-B051` – `DF1K-B250` | **200 题** | `α/β` 50 · `multi-domain` 46 · `all-β` 44 · `α+β` 36 · `all-α` 24 | `S` 44 · `M` 56 · `L` 64 · `XL` 36（`112–760 aa`） |

*(累计 **250 题**：批次之间 0 重复 / 0 PDB 重叠，且全部与原 CASP16 53 题 + 历史控制 + 预览序列 0 泄漏，全部通过 `100.0 / 1.0 / 1.0` 官方参考自评。)*

---

## 二、仓库结构与隔离要求

```text
Protein-Folding-Tasks/
├── batches/
│   ├── batch50_v1/                # 第一批：50 题（DF1K-B001–DF1K-B050）
│   │   ├── agent_inputs/          # 【模型/Rollout 端唯一可见目录】严格匿名，0 来源与 0 坐标泄露
│   │   └── examiner_only/         # 【考官端专用！跑题前务必移出 Agent 目录】含 grade_batch50.py 与 50 份参考 PDB
│   └── batch200_v1/               # 第二批：200 题（DF1K-B051–DF1K-B250，独立存放）
│       ├── agent_inputs/          # 【模型/Rollout 端唯一可见目录】set.json, tasks.json/.jsonl, prompt.txt, manifest.json
│       └── examiner_only/         # 【考官端专用！】含 grade_batch200.py、固定上游评分源码与 200 份参考 PDB
├── rollout/                       # 合作者按 Benchmark 形式正常 Rollout 的开箱即用实现
│   ├── README.zh-CN.md            # 详细接入指南（含 vLLM / OpenAI API / 自定义 CLI 接法）
│   ├── check_env.py               # 一键容器环境与 OpenMM CPU Threads=1 夹具验收（0 GPU）
│   ├── docker_runner.py           # 原版离线容器管理器（1 CPU / 2 GiB / 64 pids / 120s/step）
│   ├── rollout_openai.py          # 通用 OpenAI 兼容闭卷 Rollout 驱动（支持并发分片与 Skill 注入）
│   └── harness_child_*.py         # 原版受监督子进程协议（supervised-python-children-v1）
└── pipeline/                      # 三阶段解耦造题与失败关闭校验脚本（便于后续扩产至 1,000 题）
```

> **安全边界提醒**：启动任何模型前，请先将对应批次的 `examiner_only/` 移出答题工作区（例如 `chmod 700 /examiner_only_batch200`），确保模型、CLI 工具与容器仅能读取 `agent_inputs/`。

---

## 三、快速开始（合作者端）

### 1. 验收离线 Docker 容器环境（0 GPU / 0 API）

确认已加载镜像 `dfb-pilot:20261210-clean-v1`（`sha256:01b1d55c32300bfb20d66f725a0befa2ed37c5c12eff95fd20af640b873e8a80`），然后用任意空闲 CPU 核运行夹具自检：

```bash
python3 rollout/check_env.py --core 16
```

### 2. 运行闭卷 Rollout（以第二批 `batch200_v1` 为例；跑第一批只需改为 `batch50_v1`）

```bash
# 示例：4 路分片并发，每路绑定一个独占逻辑核
python3 rollout/rollout_openai.py   --tasks batches/batch200_v1/agent_inputs/tasks.json   --out-dir /path/to/rollout_out_batch200   --base-url http://127.0.0.1:8000/v1   --api-key EMPTY   --model <model_name>   --core 16   --shard 0/4   --max-tokens 16384
```

- 如需做 `native` vs `Skill` 配对实验，加 `--skill-file <path/to/SKILL.md>` 即可；
- 每题完整轨迹落盘至 `/path/to/rollout_out_batch200/runs/<task_id>/`（含 `messages.jsonl`、`action_XXX.py`、`result_XXX.json`、`candidate_XXX.pdb`、`artifacts/model.pdb`），并自动整理提交至 `/path/to/rollout_out_batch200/submissions/<task_id>/model.pdb`，网络/工具未知缺口自动记入 `pending.txt`（保留 `pending` 不补零）。
- 接入自有 CLI / Harness 请参考 [rollout/README.zh-CN.md](rollout/README.zh-CN.md)。

### 3. 考官端独立官方判分

```bash
# 1) 校验该批次文件完整性（Linux LF 哈希）
(cd batches/batch200_v1 && sha256sum -c SHA256SUMS.txt)

# 2) 编译固定上游 commit 9155eb6b 的官方 TMscore 二进制（需 g++）
bash /path/to/examiner_only/upstream_scorer/dfbench/scoring/build.sh

# 3) 验证 200 份参考全部通过 100.0 / 1.0 / 1.0 自评
python3 /path/to/examiner_only/grade_batch200.py --self-check

# 4) 对 Rollout 提交批量评分（输出 grading_summary.json 与 grading_table.csv）
python3 /path/to/examiner_only/grade_batch200.py   --submissions-dir /path/to/rollout_out_batch200/submissions   --pending-list /path/to/rollout_out_batch200/pending.txt   --out-dir /path/to/grading_out_batch200
```
