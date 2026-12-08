# Codex Operating Rules for awesome-llm-tech-reports (V2.0 Upgrade)

1. **Inspect Before Editing**: 每次动手前必须先读取当前目录树、数据文件、构建脚本与 `.github/workflows/`，严禁臆测文件路径或覆盖现有功能。
2. **Zero Regression on Existing Site**: 现有 Catalog / Timeline / Compare 以及每 8 小时自动更新流水线在任意阶段结束时都必须保持可用且构建零报错。
3. **Aesthetic Lock**: 前端必须严格继承现有「Living Technical Almanac + Albrecht Dürer 古典星图」视觉变量（暖纸底、深海蓝/朱砂点缀、细线排版、等宽徽章），严禁引入暗黑霓虹仪表盘风格或几百节点乱飘的力导向“毛球图”。
4. **Evidence & Fact Discipline**:
   - 严禁把 `not_disclosed` 当作 `not_adopted`；
   - 严禁把 Related Work / Baseline / 消融被拒方案标为正式采用；
   - Layer 3 预测结果绝不可写回 Layer 2 事实图谱。
5. **Repo Hygiene**: 严禁将原始 PDF、长解析 Markdown、Parquet/DuckDB 缓存或 Embedding 向量提交至主 Git 仓库，一律走 `.cache/` 并加入 `.gitignore`。
6. **Scope Control**: 每次只完成当前 Prompt 指定阶段的任务；完成后输出「修改清单 + 统计验证数据 + 测试命令输出」，然后停止等待人工确认。
