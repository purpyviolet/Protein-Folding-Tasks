# 三阶段解耦造题流水线（`pipeline/`）

- `grid_batch50_v1.json`：50 题正交配比网格（1,000 题方案的 1/20 等比切片）。
- `stage1_seed.py`：RCSB Search API 30% 非冗余聚类检索 + GraphQL 过滤 + 良性审查 + 防泄漏去重。
- `stage2_package.py`：物化匿名闭卷题包并导出上游 `set.json` 与 `tasks.json/.jsonl`。
- `validate.py`：统一失败关闭校验器（结构、序列、匿名零泄露、防泄漏、去重、良性、交付契约与自评回执）。
