# `gemini-cli-skills`：接入 `purpyviolet/Protein-Folding-Skills` 的官方 Dream-Folding-Bench Agent 配置

本目录将 [purpyviolet/Protein-Folding-Skills](https://github.com/purpyviolet/Protein-Folding-Skills)（commit `5fe7bae`）的三模块 Skill 封装为官方 `Dream-Folding-Bench`（commit `9155eb6b`）原生支持的自定义 Agent 描述文件 `agent.json`，让合作者直接用官方 `./dfb --docker run -a .../rollout/gemini-cli-skills/agent.json` 即可在 **Gemini 4 Neon (`--effort XHIGH`)** 上稳定跑出带 Skill 的完整解题轨迹。

## 包含文件
- `agent.json`：基于官方 `agents/gemini-cli/agent.json`，保留全部沙箱/网关/禁用联网与子 Agent/30 分钟超时/`thinkingLevel=XHIGH` 设置，仅增加两项：
  1. 在 `{PRIVATE}/home/.gemini/GEMINI.md` 自动写入合并后的三模块 Skill（Gemini CLI 无头 `-p` 模式原生加载为全局上下文，且在 `--isolation sandbox` 与 `--isolation container` 下均可用）；
  2. 在会话 `env` 中增加 `PYTHONPATH=/opt/dfb/evaluators/openmm`，确保 `--evaluator geometry,physics` 会话内可直接 `import openmm`（OpenMM 8.6.1）。
- `skills_official_dfb.md`：与 `agent.json` 内嵌内容逐字节一致的完整可读 Markdown（亦可用于 `rollout/rollout_openai.py --skill-file` 低内核兜底方案）。

## 相对原版 `Protein-Folding-Skills` 的最小环境适配（零改动物理与算法核心）
原版 `Protein-Folding-Skills` 针对的是旧版 `codex-cli` + `mcp__bench` + `/work` 容器；为避免在官方 `Dream-Folding-Bench` `gemini-cli` 下报错，仅做了以下最小适配：
1. **模块 1（`modular-folding-workflow`）**：去掉旧容器专用的 `mcp__bench` / `execute_python` / `harness_run_python` 与 `/work/...` 硬路径（官方 `--isolation sandbox` 下工作目录不是 `/work`，强写 `/work` 会被 Landlock 拒绝），改为使用 `gemini-cli` 自身文件/Shell 工具与当前工作目录相对路径 `./model.pdb`，并在交付前叠加官方 `python evaluate/evaluate.py model.pdb` 验收；
2. **模块 2（`torsion-domain-folding`）**：**逐字符原样保留**自 `purpyviolet/Protein-Folding-Skills`（`5fe7bae`）；
3. **模块 3（`openmm-allatom-contract`）**：在 `import openmm` 前增加 3 行 `EVALUATE_PYTHONPATH_PHYSICS` / `/opt/dfb/evaluators/openmm` 路径引导，其余代码与校验门控**逐字符原样保留**。

## 启动前 2 条免费核验命令（在 `dream-folding-bench` 仓库目录执行）
```bash
# 1) 核验 agent.json 格式与占位符（预期输出 problems: none）
./dfb --docker agents /path/to/Protein-Folding-Tasks/rollout/gemini-cli-skills/agent.json

# 2) 核验官方容器内 gemini-cli 启动与沙箱权限
./dfb --docker doctor -a /path/to/Protein-Folding-Tasks/rollout/gemini-cli-skills/agent.json
```
