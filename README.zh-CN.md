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

- **Harness + Skill（`-a`）**：`/path/to/Protein-Folding-Tasks/rollout/gemini-cli-skills/agent.json` —— 基于官方 `gemini-cli` 预集成 [purpyviolet/Protein-Folding-Skills](https://github.com/purpyviolet/Protein-Folding-Skills)（commit `5fe7bae` 三模块，自动写入 `{PRIVATE}/home/.gemini/GEMINI.md` 并配置 `PYTHONPATH=/opt/dfb/evaluators/openmm`，已去除旧容器 `/work`/`mcp__bench` 冲突）。*（如需做无 Skill 对照基线，改为 `-a gemini-cli` 即可。）*
- **模型（`-m`）**：`gemini-4-neon`，按手头实际调用资源任选以下 Provider 之一：
  - **Vertex AI（官方论文验证路径，优先推荐）**：`vertex/gemini-4-neon`（`gcloud auth application-default login` + `GOOGLE_CLOUD_PROJECT`）
  - **Gemini API Key**：`google/gemini-4-neon`（`export GEMINI_API_KEY=...`）
  - **自定义代理/中转**：按官方 `docs/models.md` 通过 `DFB_PROVIDERS` 指向自定义 JSON 配置
- **推理强度（`--effort`）**：`XHIGH`
- **其余全部 Setting 与官方 Bench 保持一致**：`--setting closed-book --evaluator geometry,physics --minutes 180 --isolation sandbox -n 24 --start-gap 30`（每题 1 物理核；并发 `-n` 可按机器空闲核数与配额下调；不加 `--prune-mb` 以完整保留轨迹；中断后重跑同一命令会自动断点续跑）

---

## 三、仓库结构与隔离要求

```text
Protein-Folding-Tasks/
├── batches/
│   ├── batch50_v1/                # 第一批：50 题（DF1K-B001–DF1K-B050）
│   │   ├── agent_inputs/          # 【模型/Rollout 端唯一可见目录】严格匿名，0 来源与 0 坐标泄露
│   │   └── examiner_only/         # 【考官端专用！跑题前务必移出 Agent 目录】含 grade_batch50.py 与 50 份参考 PDB
│   └── batch200_v1/               # 第二批：200 题（DF1K-B051–DF1K-B250，独立存放）
│       ├── agent_inputs/          # 【模型/Rollout 端唯一可见目录】set.json, tasks.json/.jsonl, prompt.txt, manifest.json
│       └── examiner_only/         # 【考官端专用！】含 grade_batch200.py、固定上游评分源码与 200 份参考 PDB
├── rollout/                       # Rollout 配置、带 Skill 的官方 agent.json 与低内核/OpenAI 兜底驱动
│   ├── README.zh-CN.md            # 详细接入指南（官方 ./dfb --docker 与自定义 OpenAI/vLLM 两种方式）
│   ├── gemini-cli-skills/         # 预集成 purpyviolet/Protein-Folding-Skills 的官方 gemini-cli 配置
│   │   ├── agent.json             # 直接传给 `./dfb --docker run -a .../rollout/gemini-cli-skills/agent.json`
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
docker/build.sh          # 构建官方 dream-folding-bench:1.0.0 与 dream-folding-bench-session:1.0.0
docker/check_image.sh    # 可选：运行官方镜像完整性自检
./dfb --docker doctor    # 必检：确认宿主机环境（官方沙箱要求 Linux 内核 >= 6.12 / Landlock v6）
./dfb --docker providers # 必检：确认当前凭据（Vertex AI / Gemini API / 自定义 provider）已就绪
```

> - 闭卷模式（`--setting closed-book`）**无需下载** PDB 镜像或序列数据库，构建完官方镜像即可运行。
> - **低内核兜底**：若 `./dfb --docker doctor` 提示宿主机 Linux 内核 `< 6.12`（不支持 Landlock v6），请换用 `>= 6.12` 宿主机，或改用下方 **2B 备选方式**（同样基于官方 `dream-folding-bench-session:1.0.0` 镜像，无内核版本限制）。

### 2A. 推荐方式：直接用官方 `./dfb --docker` 跑 `gemini-cli-skills`（已接 `Protein-Folding-Skills`）+ `gemini-4-neon` (`XHIGH`)

本仓库每个批次的 `agent_inputs/set.json` 与官方 `dfbench/datasets.py` 格式完全一致。将 `set.json` 与 `examiner_only/references/` 放入标准数据集目录即可直接接入官方 `--setting closed-book`（官方框架自动把 `references/` 严格留在考官侧，答题会话不可见）：

```bash
# 以第二批 batch200_v1 为例（跑第一批只需替换为 batch50_v1）
mkdir -p /path/to/dfb_datasets/batch200_v1
cp /path/to/Protein-Folding-Tasks/batches/batch200_v1/agent_inputs/set.json /path/to/dfb_datasets/batch200_v1/set.json
cp -r /path/to/Protein-Folding-Tasks/batches/batch200_v1/examiner_only/references /path/to/dfb_datasets/batch200_v1/references

# 0) 免费核验带 Skill 的 agent.json 与容器启动（预期 problems: none）
SKILL_AGENT=/path/to/Protein-Folding-Tasks/rollout/gemini-cli-skills/agent.json
./dfb --docker agents "$SKILL_AGENT"
./dfb --docker doctor -a "$SKILL_AGENT"

# 1) 1 题零费用烟测（验证 Docker + 数据集 + 官方自动评分全链路）
./dfb --docker run -a baseline-extended -m none -d /path/to/dfb_datasets/batch200_v1 --setting closed-book --targets DF1K-B051 --minutes 1

# 2) 1 题真实模型 + Skill 烟测（确认凭据 + GEMINI.md Skill 注入 + OpenMM + XHIGH 正常出轨迹）
#    按手头资源选择 `-m vertex/gemini-4-neon`（Vertex AI，官方已验证）或 `-m google/gemini-4-neon`（GEMINI_API_KEY）
./dfb --docker run   -a "$SKILL_AGENT"   -m vertex/gemini-4-neon   --effort XHIGH   -d /path/to/dfb_datasets/batch200_v1   --setting closed-book   --evaluator geometry,physics   --targets DF1K-B051   --minutes 15

# 3) 正式全量闭卷 Rollout（已接入 Protein-Folding-Skills；其余参数全部与官方 Bench 默认一致）
./dfb --docker run   -a "$SKILL_AGENT"   -m vertex/gemini-4-neon   --effort XHIGH   -d /path/to/dfb_datasets/batch200_v1   --setting closed-book   --evaluator geometry,physics   --minutes 180   -n 24 --start-gap 30
```

> **使用 `./dfb --docker` 的两个关键注意事项**：
> - 请直接用上面的命令行 `-d /path/to/dfb_datasets/<batch>` 启动，**不要在 `--docker` 模式下用 `-c rollout/gemini_neon_xhigh.toml`**（官方 `dfbench/docker.py` 只会自动挂载命令行参数中的路径，不会自动挂载 `.toml` 文件内部写的外部 `dataset` 目录；`rollout/gemini_neon_xhigh.toml` 仅适用于宿主机原生 `./dfb run -c`）。
> - 所有完整对话轨迹（`stream-json`）、`/work` 产物、`model.pdb` 及自动官方评分（`units.jsonl`）均保存在 `dream-folding-bench` 仓库的 `runs/<run_name>/` 下；若中途中断，重新执行同一命令即可自动续跑未完成题目。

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
