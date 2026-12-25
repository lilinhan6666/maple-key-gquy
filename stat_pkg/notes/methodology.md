# 统计方法与质量审计规范（`pv-stat-audit`）

## 1. 原始列先审后派生与 4 张质量账本

所有表在执行任何 `derive` 派生列之前，必须先针对原始列完成 4 张独立质量账本落盘：
1. `quality_missing.csv`：每列缺失条数、缺失率与样本行号；在 `cleaned.csv` 中缺测严格留空 `""`，绝不填 `0`，实测真零原样保留。
2. `quality_invalid_numeric.csv`：数值主导列中无法解析为实数的原始字符串（如 `"24.5*"`、`"err"`），在 `cleaned.csv` 中同步置空。
3. `quality_exact_duplicates.csv`：全列完全一致的精确重复组。**默认保留精确重复不做静默删除**，且 `deduplicated_rows` 基于已清洗的 `cleaned_rows` 构造，自动对全部通过的确认性检验追加去重敏感性对照。
4. `quality_outliers.csv`：同步标记 Tukey `1.5×IQR` 与 Modified Z-score（`|0.6745*(x-med)/MAD| > 3.5`）离群点。

## 2. 列角色分级保护（硬拦截 vs Advisory）

- **硬拦截**：仅当列在 `plan["column_roles"]` 中被显式声明为 `categorical`/`categorical_coded`/`group`/`identifier`，或低基数整数列的列名明显为类别码（`class`/`group`/`category`/`cluster`/`code`/`label`/`type`/`species`/`cultivar`）时，在 `ols`/`pearson`/`spearman` 中拦截（单条测试隔离为 `estimation_stopped: true`，不牵连其余检验与 5 表产出）。
- **低基数整数实验量放行**：如龄期 `age=[7,14,28,56]`、剂量、温度、天数等非类别码整数列，正常执行回归/相关并在该项结果的 `warnings[]` 与 `assumptions` 中附加 `low_cardinality_integer_predictor_advisory`。

## 3. 自动探索、内嵌计划与 13+ 统计方法

- **内嵌计划与全列探索初筛**：未传 `--plan` 时优先自动编译执行 `case.json` 中的 `analysis_plan`/`derive`/`tests`；真正无计划时进入 `auto_exploratory`，对最多前 20 个连续列与主分组列全量运行 `auto` 组间检验并做 Holm 校正，同时补充核心连续变量对相关初筛。
- **AST 派生与子组过滤**：支持 `expr`（四则/幂次/安全数学函数）、`type: "bin"`（多区间 `bins`+`labels` 或 `threshold` 二分）、`type: "ratio"`（安全除零置空）及计划级/单测试级 `where`/`filter` 条件过滤。
- **13+ 方法与容错**：覆盖 `describe`、`auto`、`welch_t`/`student_t`/`mann_whitney`、`anova`/`welch_anova`/`kruskal`（+ Holm 事后 `posthoc.csv`）、`paired_t`/`wilcoxon`（可省 `id_col` 按行号配对，捕获全零差值异常诚实停估）、`pearson`/`spearman`（Fisher-z CI）、`chi_square`（任意 `r×c` + Cramér's V）/ `fisher`、`ols`（HC3 SE/CI、Shapiro 残差正态性、Cook's D `> 4/n` 重拟合、Ramsey RESET-2）；`table` 键支持去扩展名与唯一表回退匹配。

## 4. 可编辑 SVG 诊断图与数据指纹

- 诊断图采用纯矢量 XML `<svg>` 生成（落盘 `figures/*.svg`），并在根元素写入 `data-analysis-id` 与基于精确绘制数组计算的 16 位 SHA-256 `data-fingerprint`，供 `verify` 独立回算防漂移。
