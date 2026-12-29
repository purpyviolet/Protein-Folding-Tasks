# Examiner-Only 独立评分包说明（`batch200_v1`，200 题）

> 严禁将本目录放入答题 Agent 可读路径或挂载进推理容器！

1. 编译官方 `TMscore`：
   ```bash
   bash upstream_scorer/dfbench/scoring/build.sh
   ```
2. 运行 200 题参考自检（验证所有参考 SHA-256 及 `100.0 / 1.0 / 1.0` 自评）：
   ```bash
   python3 grade_batch200.py --self-check
   ```
3. 对模型提交目录（`<dir>/DF1K-B051/model.pdb` ... `<dir>/DF1K-B250/model.pdb`）批量评分：
   ```bash
   python3 grade_batch200.py --submissions-dir /path/to/preds --out-dir /path/to/grading_out
   ```
