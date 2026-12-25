# 统计方法与质量审计规范（`pv-stat-audit`）

## 1. 原始列先审后派生与 4 张质量账本

所有表在执行任何 `derive` 派生列之前，必须先针对原始列完成 4 张独立质量账本落盘：
1. `quality_missing.csv`：每列缺失条数、缺失率与样本行号。
2. `quality_invalid_numeric.csv`：数值主导列中无法解析为实数的原始字符串（如 `"24.5*"`、`"err"`）。
3. `quality_exact_duplicates.csv`：全列完全一致的精确重复组。**默认保留精确重复不做静默删除**，且一旦检出精确重复，自动对全部确认性检验追加一份“去重后敏感性重算”对照。
4. `quality_outliers.csv`：同步标记 Tukey `1.5×IQR` 与 Modified Z-score（`|0.6745*(x-med)/MAD| > 3.5`）离群点。

## 2. 低基数整数编码分组列保护

- 当某数值列全部为整数且唯一值个数满足 `2 <= n_unique <= 6`（如工艺配方编号 `1/2/3` 或批次码 `0/1/2`）时，自动标记为 `low_cardinality_integer_group`。
- 在 `ols`、`pearson`、`spearman` 中禁止将其误当连续自变量，触发硬拦截 `low_cardinality_integer_group_used_as_continuous`（仅在显式配置 `"allow_integer_code_as_continuous": true` 时放行）。

## 3. 自动探索 vs 确认性 12+1 统计方法

- **自动探索模式**（未提供 `--plan`）：显式标明 `mode: "auto_exploratory"`，对所有可读表计算描述统计、4 张质量账本并执行初步分组筛选，明确区别于预先注册的确认性假设检验。
- **确认性计划模式**（`--plan`）：支持 AST 安全 `derive` 与 12 类标准检验 + 完整诊断 OLS：
  - 独立分组：`welch_t`、`student_t`、`mann_whitney`、`anova`、`welch_anova`、`kruskal`（多组自动附 Holm-Bonferroni 两两事后并导出 `posthoc.csv`）；
  - 配对比较：`paired_t`、`wilcoxon`（按 `id_col` 配对）；
  - 相关分析：`pearson`、`spearman`（含 Fisher-z 变换 95% CI）；
  - 分类列联表：`chi_square`、`fisher`（2×2 输出 OR、RD 与 95% CI，期望 `< 1` 或零频格时安全停估）；
  - 回归分析：`ols`（单/多元回归、HC3 稳健标准误与 95% CI、Shapiro-Wilk/Jarque-Bera 残差正态性检验、Cook's D `> 4/n` 剔除重拟合、Ramsey RESET-2 设定检验）。
- **零方差诚实停估**：样本零方差或稀疏退化时置 `estimation_stopped: true` 并写明原因，严禁返回 `NaN`/`Infinity`。

## 4. 可编辑 SVG 诊断图与数据指纹

- 诊断图采用纯矢量 XML `<svg>` 生成（100% 文本可编辑，无外部绘图依赖），并在根元素写入 `data-analysis-id` 与基于精确绘制数组计算的 16 位 SHA-256 `data-fingerprint`，供 `verify` 独立回算防漂移。
