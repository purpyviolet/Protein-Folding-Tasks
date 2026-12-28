# Protein-Folding-Tasks

与 **Dream-Folding-Bench** 执行协议及评分合同完全对齐的**生物蛋白质闭卷折叠题库、离线沙箱 Rollout 框架与独立考官评分工具**（面向大模型采轨迹与小模型 SFT / RL / OPD 蒸馏训练）。

> **English documentation**: see [README.md](README.md).

---

## 一、仓库结构与隔离要求

```text
Protein-Folding-Tasks/
├── batches/
│   └── batch50_v1/
│       ├── agent_inputs/          # 【模型/Rollout 端唯一可见目录】严格匿名，0 来源与 0 坐标泄露
│       │   ├── set.json           # 与原 Dream-Folding-Bench datasets/casp16/set.json 同构（pdb=null）
│       │   ├── tasks.json         # 50 题完整匿名闭卷题面（逐字节一致）
│       │   ├── tasks.jsonl
│       │   ├── prompt.txt         # 原版闭卷提示模板
│       │   └── manifest.json      # 50 题序列与题面 SHA-256 清单
│       └── examiner_only/         # 【考官端专用！跑题前务必移至 Agent 不可访问的独立目录】
│           ├── grade_batch50.py   # 一键 50/50 参考自检与批量官方判分脚本
│           ├── validate_pilot_pdb.py
│           ├── references_manifest.json
│           ├── references/        # 50 份标准实验参考 PDB（仅私有同步时包含；公开仓库不含）
│           └── upstream_scorer/   # 固定上游 commit 9155eb6b 官方评分源码 + TMscore.cpp
├── rollout/                       # 合作者按 Benchmark 形式正常 Rollout 的开箱即用实现
│   ├── README.zh-CN.md            # 详细接入指南（含 vLLM / OpenAI API / 自定义 CLI 接法）
│   ├── check_env.py               # 一键容器环境与 OpenMM CPU Threads=1 夹具验收（0 GPU）
│   ├── docker_runner.py           # 原版离线容器管理器（1 CPU / 2 GiB / 64 pids / 120s/step）
│   ├── rollout_openai.py          # 通用 OpenAI 兼容闭卷 Rollout 驱动（支持并发分片与 Skill 注入）
│   └── harness_child_*.py         # 原版受监督子进程协议（supervised-python-children-v1）
└── pipeline/                      # 三阶段解耦造题与失败关闭校验脚本（便于后续扩产至 1,000 题）
```

> **安全边界提醒**：启动任何模型前，请先将 `batches/batch50_v1/examiner_only/` 移出答题工作区（例如 `chmod 700 /examiner_only_batch50`），确保模型、CLI 工具与容器仅能读取 `agent_inputs/`。

---

## 二、快速开始（合作者端）

### 1. 验收离线 Docker 容器环境（0 GPU / 0 API）

确认已加载镜像 `dfb-pilot:20261210-clean-v1`（`sha256:01b1d55c32300bfb20d66f725a0befa2ed37c5c12eff95fd20af640b873e8a80`），然后用任意空闲 CPU 核运行夹具自检：

```bash
python3 rollout/check_env.py --core 16
```

### 2. 运行闭卷 Rollout（支持 vLLM / OpenAI / Gemini / DeepSeek 等任意兼容接口）

```bash
# 示例：4 路分片并发，每路绑定一个独占逻辑核
python3 rollout/rollout_openai.py   --tasks batches/batch50_v1/agent_inputs/tasks.json   --out-dir /path/to/rollout_out   --base-url http://127.0.0.1:8000/v1   --api-key EMPTY   --model <model_name>   --core 16   --shard 0/4   --max-tokens 16384
```

- 如需做 `native` vs `Skill` 配对实验，加 `--skill-file <path/to/SKILL.md>` 即可；
- 每题完整轨迹落盘至 `/path/to/rollout_out/runs/<task_id>/`（含 `messages.jsonl`、`action_XXX.py`、`result_XXX.json`、`candidate_XXX.pdb`、`artifacts/model.pdb`），并自动整理提交至 `/path/to/rollout_out/submissions/<task_id>/model.pdb`，网络/工具未知缺口自动记入 `pending.txt`（保留 `pending` 不补零）。
- 接入自有 CLI / Harness 请参考 [rollout/README.zh-CN.md](rollout/README.zh-CN.md)。

### 3. 考官端独立官方判分

```bash
# 1) 编译固定上游 commit 9155eb6b 的官方 TMscore 二进制（需 g++）
bash /path/to/examiner_only/upstream_scorer/dfbench/scoring/build.sh

# 2) 验证 50 份参考全部通过 100.0 / 1.0 / 1.0 自评
python3 /path/to/examiner_only/grade_batch50.py --self-check

# 3) 对 Rollout 提交批量评分（输出 grading_summary.json 与 grading_table.csv）
python3 /path/to/examiner_only/grade_batch50.py   --submissions-dir /path/to/rollout_out/submissions   --pending-list /path/to/rollout_out/pending.txt   --out-dir /path/to/grading_out
```

---

## 三、`batch50_v1` 题库分布与质控标准

- **折叠大类**：`alpha/beta` 12 题（24%）、`multi-domain` 12 题（24%）、`all-beta` 11 题（22%）、`alpha+beta` 9 题（18%）、`all-alpha` 6 题（12%）。
- **序列长度**：`116–713 aa`（`S` 110–179: 11 题 / `M` 180–299: 15 题 / `L` 300–499: 15 题 / `XL` 500–850: 9 题）。
- **质控与防泄漏**：来自公开 RCSB PDB 30% 非冗余聚类高分辨率 X-ray 良性单体晶体结构（0 突变、0 非标残基、0 缺失原子），已相对原 CASP16 53 题 + 历史控制 16 题 + 生物预览 5 题 + 试产 10 题完成防泄漏筛查（0 命中），50/50 远端自评均达 `GDT_TS=100.0 / TM=1.0 / lDDT=1.0 / lDDT_CA=1.0`。
