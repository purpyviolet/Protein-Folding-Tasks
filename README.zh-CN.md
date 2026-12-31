# Protein-Folding-Tasks

与 **Dream-Folding-Bench**（`closed-book` 闭卷协议）及评分合同完全对齐的**生物蛋白质闭卷折叠题库、离线 Rollout 工具与独立考官评分包**（面向大模型采轨迹与小模型 SFT / RL / OPD 蒸馏训练）。

> **English documentation**: see [README.md](README.md).

---

## 一、已发布批次总览（各批次独立存放、全局连续编号且严格去重）

| 批次 | 目录 | 题号范围 | 题量 | 折叠大类配比 | 长度分桶与范围 |
| :--- | :--- | :---: | :---: | :--- | :--- |
| **第一批** | `batches/batch50_v1/` | `DF1K-B001` – `DF1K-B050` | **50 题** | `α/β` 12 · `multi-domain` 12 · `all-β` 11 · `α+β` 9 · `all-α` 6 | `S` 11 · `M` 15 · `L` 15 · `XL` 9（`116–713 aa`） |
| **第二批** | `batches/batch200_v1/` | `DF1K-B051` – `DF1K-B250` | **200 题** | `α/β` 50 · `multi-domain` 46 · `all-β` 44 · `α+β` 36 · `all-α` 24 | `S` 44 · `M` 56 · `L` 64 · `XL` 36（`112–760 aa`） |

*(累计 **250 题**：批次之间 0 重复 / 0 PDB 重叠，且全部与原 CASP16 53 题 + 历史控制 + 预览序列 0 泄漏，全部通过 `100.0 / 1.0 / 1.0` 官方参考自评。)*

---

## 二、指定 Rollout 模型、Harness、Skill 与官方对齐 Setting

仓库同时提供两套已预集成 [purpyviolet/Protein-Folding-Skills](https://github.com/purpyviolet/Protein-Folding-Skills)（commit `5fe7bae` 三模块 + `PYTHONPATH=/opt/dfb/evaluators/openmm`）的官方 Harness 描述：
- **Antigravity CLI（默认，面向后续 Qwen 接 Antigravity 轨迹对齐）**：`rollout/antigravity-skills/agent.json`（`agy 1.5.18`，5 个原生工具 `read_file / write_file / edit_file / run_command / manage_task` + 后台任务异步唤醒，Skill 嵌入 `solo.md`，需 `docker/build.sh --agents antigravity`、`--isolation container`、小写 `--effort xhigh`）
- **Gemini CLI（论文基线对照）**：`rollout/gemini-cli-skills/agent.json`（`gemini-cli 0.71.1`，Skill 注入 `GEMINI.md`，`--isolation sandbox`、`--effort XHIGH`）
- **模型（`-m`）**：`gemini-4-neon`，按手头实际调用资源选择 Provider：`mr/gemini-4-neon`（自定义 `DFB_PROVIDERS`，`apis: ["gemini"]`）、`vertex/gemini-4-neon`（Vertex AI ADC）或 `google/gemini-4-neon`（`GEMINI_API_KEY`）
- **其余全部 Setting 显式传参对齐官方 Bench**：`--setting closed-book --evaluator geometry,physics --minutes 180 --rerun paper -k 1 -n 12 --start-gap 30`（每题 1 物理核；并发 `-n` 按机器核数与配额调整；**不要传 `--prune-mb`** 以完整保留全部轨迹与工作区）
- **分批推进顺序**：**先跑 `DF1K-B001` 与 `gemini-cli` 同题对照，再打第一批 50 题（`batch50_v1`，`DF1K-B001`–`DF1K-B050`）**，用 `rollout/verify_dfb_run.py` 验收 50/50 完整轨迹无误后，再启动第二批 200 题（`batch200_v1`）。

---

## 三、仓库结构与隔离要求

```text
Protein-Folding-Tasks/
├── batches/
│   ├── batch50_v1/                # 第一批（优先跑并验收）：50 题（DF1K-B001–DF1K-B050）
│   │   ├── agent_inputs/          # 【模型/Rollout 端唯一可见目录】严格匿名，0 来源与 0 坐标泄露
│   │   └── examiner_only/         # 【考官端专用！跑题前务必移出 Agent 目录】含 grade_batch50.py 与 50 份参考 PDB
│   └── batch200_v1/               # 第二批（第一批验收通过后再跑）：200 题（DF1K-B051–DF1K-B250）
│       ├── agent_inputs/          # 【模型/Rollout 端唯一可见目录】set.json, tasks.json/.jsonl, prompt.txt, manifest.json
│       └── examiner_only/         # 【考官端专用！】含 grade_batch200.py、固定上游评分源码与 200 份参考 PDB
├── rollout/                       # Rollout 配置、带 Skill 的官方 agent.json、准备/验收脚本与兜底驱动
│   ├── README.zh-CN.md            # 详细接入指南（Antigravity CLI / Gemini CLI / 自定义 OpenAI 驱动）
│   ├── prepare_dfb_dataset.py     # 一键校验 SHA256SUMS、组装数据集并输出带本机绝对路径与全显式参数的命令
│   ├── verify_dfb_run.py          # 一键验收完整轨迹（兼容 antigravity solo.md 与 gemini-cli GEMINI.md）
│   ├── antigravity-skills/        # 预集成 Protein-Folding-Skills 的官方 Antigravity CLI (agy 1.5.18) 配置
│   │   ├── agent.json             # 传给 `./dfb --docker run -a .../rollout/antigravity-skills/agent.json --isolation container --effort xhigh`
│   │   ├── stream.py              # 上游 Dream-Folding-Bench 9155eb6b 原版 antigravity 流解析器
│   │   ├── skills_antigravity_dfb.md
│   │   └── README.zh-CN.md
│   ├── gemini-cli-skills/         # 预集成 Protein-Folding-Skills 的官方 gemini-cli (0.71.1) 配置
│   │   ├── agent.json             # 传给 `./dfb --docker run -a .../rollout/gemini-cli-skills/agent.json --isolation sandbox --effort XHIGH`
│   │   ├── skills_official_dfb.md # 与 agent.json 内嵌逐字节一致的三模块 Skill 文档
│   │   └── README.zh-CN.md        # 适配说明与免费核验命令
│   ├── gemini_neon_xhigh.toml     # 宿主机原生 `./dfb run -c` 作业模板（注意：不用于 --docker 外部数据集）
│   ├── check_env.py               # 一键官方镜像与 OpenMM CPU Threads=1 夹具验收（0 GPU）
│   ├── docker_runner.py           # 离线受限容器管理器（默认使用官方 dream-folding-bench-session:1.0.0）
│   ├── rollout_openai.py          # 可选兜底：通用 OpenAI 兼容闭卷 Rollout 驱动（低内核宿主机 / vLLM）
│   └── harness_child_*.py         # 原版受监督子进程协议（supervised-python-children-v1）
└── pipeline/                      # 三阶段解耦造题与失败关闭校验脚本（便于后续扩产至 1,000 题）
```

> **安全边界提醒**：使用自有 Agent 或 `rollout/` 跑题前，请先将对应批次的 `examiner_only/` 移出答题工作区（例如 `chmod 700 /examiner_only_batch200`），确保模型、CLI 工具与容器仅能读取 `agent_inputs/`。（若使用官方 `./dfb --docker`，其考官端与会话容器已原生隔离 `references/`。）

---

## 四、快速开始（使用 Dream-Folding-Bench 官方 Docker Closed-Book 环境）

### 1. 按官方仓库构建标准 Docker 镜像

直接拉取 [google-research/dream-folding-bench](https://github.com/google-research/dream-folding-bench) 官方仓库（固定 commit `9155eb6b33553d38b9bc377331c68e477ec54b61`，版本 `1.0.0`）并按官方流程一键构建：

```bash
git clone -c core.autocrlf=false https://github.com/google-research/dream-folding-bench.git
cd dream-folding-bench
git switch --detach 9155eb6b33553d38b9bc377331c68e477ec54b61
docker/build.sh --agents antigravity         # 构建含 agy 1.5.18 的官方镜像（仅跑 gemini-cli 可省略 --agents）
docker/check_image.sh                        # 可选：运行官方镜像完整性自检
./dfb --docker doctor --isolation container  # 必检：确认宿主机环境（官方沙箱要求 Linux 内核 >= 6.12 / Landlock v6）
./dfb --docker providers                     # 必检：确认当前凭据（MR / Vertex AI / Gemini API）已就绪
```

> - 闭卷模式（`--setting closed-book`）**无需下载** PDB 镜像或序列数据库，构建完官方镜像即可运行。
> - **低内核兜底**：若 `./dfb --docker doctor` 提示宿主机 Linux 内核 `< 6.12`（不支持 Landlock v6），请换用 `>= 6.12` 宿主机（或 Linux 6.12 虚拟机），或改用下方 **2B 备选方式**（同样基于官方 `dream-folding-bench-session:1.0.0` 镜像，无内核版本限制）。

### 2A. 推荐方式：用 `antigravity-skills`（`agy`）先跑 `DF1K-B001` 同题对照，再跑第一批 50 题（`batch50_v1`）

先在 `Protein-Folding-Tasks` 仓库运行零依赖准备脚本——它会自动校验 `SHA256SUMS.txt`、组装数据集，并输出**带合作者本机绝对路径与全部显式参数的完整命令**（如需切回 `gemini-cli`，加 `--harness gemini-cli`）：

```bash
# 在 Protein-Folding-Tasks 目录运行（--provider 按实际配置填 mr / vertex / google）
python3 rollout/prepare_dfb_dataset.py --batch batch50_v1 --harness antigravity --out-dir ~/dfb_datasets/batch50_v1 --provider mr
```

随后切到 `dream-folding-bench` 目录直接复制执行脚本输出的命令（若宿主机默认 `python3` 版本 `< 3.11`，在 `./dfb` 前加 `DFB_PYTHON=/path/to/python3.11+`）：

```bash
SKILL_AGENT=/path/to/Protein-Folding-Tasks/rollout/antigravity-skills/agent.json
DATASET_DIR=~/dfb_datasets/batch50_v1
RUNS_DIR=~/dfb_datasets/batch50_v1_runs

# 0) 免费核验带 Skill 的 agent.json 与容器启动（预期 problems: none）
./dfb --docker agents "$SKILL_AGENT"
./dfb --docker doctor -a "$SKILL_AGENT" --isolation container

# 1) 1 题零费用烟测（验证 Docker + 数据集 + 官方自动评分全链路）
./dfb --docker run -a baseline-extended -m none -d "$DATASET_DIR" -o "$RUNS_DIR" --name batch50_baseline_smoke_container --setting closed-book --isolation container --targets DF1K-B001 --minutes 1

# 2) DF1K-B001 180 分钟完整对照（Antigravity CLI + Protein-Folding-Skills；注意小写 --effort xhigh）
./dfb --docker run   -a "$SKILL_AGENT" -m mr/gemini-4-neon --effort xhigh   -d "$DATASET_DIR" -o "$RUNS_DIR" --name batch50_v1_DF1K-B001_180m_antigravity_xhigh_skills   --setting closed-book --evaluator geometry,physics --isolation container   --rerun paper -k 1 --targets DF1K-B001 --minutes 180

python3 /path/to/Protein-Folding-Tasks/rollout/verify_dfb_run.py   --batch batch50_v1 --run-dir "$RUNS_DIR/batch50_v1_DF1K-B001_180m_antigravity_xhigh_skills" --targets DF1K-B001

# 3) 对照验收通过后，启动第一批 50 题正式闭卷 Rollout（不传 --prune-mb 保留完整轨迹）
./dfb --docker run   -a "$SKILL_AGENT" -m mr/gemini-4-neon --effort xhigh   -d "$DATASET_DIR" -o "$RUNS_DIR" --name batch50_v1_antigravity_xhigh_skills   --setting closed-book --evaluator geometry,physics --isolation container   --rerun paper -k 1 --minutes 180 -n 12 --start-gap 30

# 4) 跑完自动验收 50/50 完整轨迹与评分（全部 ok=true 后再用 --batch batch200_v1 跑第二批）
python3 /path/to/Protein-Folding-Tasks/rollout/verify_dfb_run.py   --batch batch50_v1 --run-dir "$RUNS_DIR/batch50_v1_antigravity_xhigh_skills"
```

> **使用 `./dfb --docker` 的关键注意事项**：
> - 请直接用上面的命令行 `-d "$DATASET_DIR"` 和 `-o "$RUNS_DIR"` 启动，**不要在 `--docker` 模式下用 `-c rollout/gemini_neon_xhigh.toml`**（官方 `dfbench/docker.py` 只会自动挂载命令行参数中的路径，不会自动挂载 `.toml` 内部写的外部 `dataset` 目录；`rollout/gemini_neon_xhigh.toml` 仅适用于宿主机原生 `./dfb run -c`）。
> - **完整轨迹落盘清单（`$RUNS_DIR/<run_name>/`）**：每题均完整保留 `sessions/tNNN.trace/{raw.jsonl, events.jsonl, network.log, result.json, models/, evaluations/}`（完整 `stream-json`、思维/工具调用时间线、网关调用日志与中间结构快照）、`sessions/tNNN/`（完整工作目录含 `core.py`/`model.pdb`）、`sessions/tNNN.private/home/.gemini/GEMINI.md`、`targets.json`、`run.json` 与 `units.jsonl` 官方评分；中途中断重跑同一命令会自动续跑。

### 2B. 备选方式：使用 `rollout/` 对接自定义 OpenAI/vLLM 服务（复用官方 session 镜像）

若需直接对接本地 vLLM 或任意 OpenAI 兼容 `/v1/chat/completions` 接口，可使用本仓库 `rollout/`，默认直接启动第 1 步构建出的官方会话镜像 `dream-folding-bench-session:1.0.0`：

```bash
# 1) 验证官方会话镜像与 OpenMM CPU Threads=1（0 GPU / 0 API）
python3 rollout/check_env.py --core 16

# 2) 运行闭卷 Rollout（以第二批 batch200_v1 为例；跑第一批改为 batch50_v1）
python3 rollout/rollout_openai.py   --tasks batches/batch200_v1/agent_inputs/tasks.json   --out-dir /path/to/rollout_out_batch200   --base-url http://127.0.0.1:8000/v1   --api-key EMPTY   --model <model_name>   --core 16   --shard 0/4   --max-tokens 16384
```

- 如需做 `native` vs `Skill` 配对实验，加 `--skill-file <path/to/SKILL.md>` 即可；
- 每题完整轨迹落盘至 `/path/to/rollout_out_batch200/runs/<task_id>/`（含 `messages.jsonl`、`action_XXX.py`、`result_XXX.json`、`candidate_XXX.pdb`、`artifacts/model.pdb`），并自动整理提交至 `/path/to/rollout_out_batch200/submissions/<task_id>/model.pdb`，网络/工具未知缺口自动记入 `pending.txt`（保留 `pending` 不补零）。
- 详细参数与自有 CLI 接入方式见 [rollout/README.zh-CN.md](rollout/README.zh-CN.md)。

### 3. 考官端独立官方判分（适用于方式 2B 或外部提交重评）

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
