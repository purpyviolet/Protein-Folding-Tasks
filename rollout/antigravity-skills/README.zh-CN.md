# `antigravity-skills`：接入 `purpyviolet/Protein-Folding-Skills` 的官方 Dream-Folding-Bench Antigravity CLI 配置

本目录将 [purpyviolet/Protein-Folding-Skills](https://github.com/purpyviolet/Protein-Folding-Skills)（commit `5fe7bae`）三模块封装为官方 `Dream-Folding-Bench`（commit `9155eb6b`）原生支持的 Antigravity CLI（`agy 1.5.18`）自定义 Agent 描述，便于采集与 Antigravity 工具链完全同构的 Gemini 4 Neon 轨迹（供后续 Qwen 接 Antigravity 的 SFT / RL / OPD 训练使用）。

## 包含文件
- `agent.json`：基于官方 `agents/antigravity/agent.json`，保留全部容器隔离（`pty` + `listen`）、`solo` 主 Agent（5 个核心工具：`read_file / write_file / edit_file / run_command / manage_task`）、禁用联网/子 Agent/MCP、`maxOutputTokens=65536`、`--print-timeout {MINUTES}m` 与 `gemini` 协议端点，增加两项：
  1. 将三模块 Skill 直接嵌入 `{PRIVATE}/home/.gemini/config/agents/solo.md`（紧接官方 `<identity>` 与 `<work_efficiently>` 之后）；
  2. 在 `env` 中增加 `PYTHONPATH=/opt/dfb/evaluators/openmm`，确保 `--evaluator geometry,physics` 会话内可直接 `import openmm`（OpenMM 8.6.1）。
- `stream.py`：逐字节取自官方 `Dream-Folding-Bench @ 9155eb6b` 的 `agents/antigravity/stream.py`（`agent.json` 通过 `"stream": "stream.py:events"` 调用）。
- `skills_antigravity_dfb.md`：与 `agent.json` 内嵌内容一致的可读三模块 Skill 文档（模块 1 适配 `agy` 5 工具并明确禁止 `sleep` 与 `manage_task(status)` 循环轮询、要求配 `NotificationTimeoutSeconds=300` 并在有活跃后台任务时结束本轮等 `<SYSTEM_MESSAGE>` 唤醒；模块 2 逐字符原样保留；模块 3 仅增 3 行 OpenMM 路径引导）。

## 使用前必须完成的 3 件事
1. **构建带 `antigravity` 的官方镜像**（默认 `docker/build.sh` 不含 `agy`）：
   ```bash
   cd /path/to/dream-folding-bench
   docker/build.sh --agents antigravity
   ```
2. **强制使用 `--isolation container`**（`agy` 需要 `pty` 与本地端口监听，不支持 `sandbox` 模式）。
3. **推理强度传小写 `--effort xhigh`**（`agy` 拼接模型 slug `gemini-4-neon-xhigh`，传大写会拒跑）。

## 启动前免费预检与 `DF1K-B001` 同题对照命令
```bash
AGY_AGENT=/path/to/Protein-Folding-Tasks/rollout/antigravity-skills/agent.json
./dfb --docker agents "$AGY_AGENT"
./dfb --docker doctor -a "$AGY_AGENT" --isolation container

# DF1K-B001 180 分钟完整对照（将 mr 换为 vertex 或 google 均可）
./dfb --docker run \
  -a "$AGY_AGENT" -m mr/gemini-4-neon --effort xhigh \
  -d /path/to/dfb_datasets/batch50_v1 -o /path/to/runs_agy \
  --name b001_180_antigravity_skills \
  --setting closed-book --evaluator geometry,physics --isolation container \
  --rerun paper -k 1 --targets DF1K-B001 --minutes 180
```
