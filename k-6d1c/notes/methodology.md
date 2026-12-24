# 统计方法与工程边界规范（`pv-study-flow`）

## 1. 数据接入、清洗与派生红线

1. **多编码只读文本**：自动识别 UTF-16、UTF-8-SIG (BOM)、UTF-8 与 GB18030，并自动探测逗号、制表符与分号分隔符。
2. **冻结 SQLite 只读快照**：打开前检查同名 `-wal` 文件，若存在非空 `-wal` 立即拒绝（`unmerged_wal_detected`），防止 `immutable=1` 静默读取陈旧数据；随后以 `mode=ro&immutable=1` 打开、执行 `PRAGMA query_only = ON` 并安装 `set_authorizer` 白名单，仅允许只读 `SELECT`/`WITH` 与元数据 `PRAGMA`。
3. **双源镜像防翻倍**：当提供 `mirror_source` 时，仅执行主键集合差与共享列逐格核对，将差异记入 `mirror_reconciliation` 与软告警，严禁把同一数据的两份拷贝拼接导致 `n` 翻倍。
4. **防多对多联表膨胀**：联表前检查两侧连接键基数；一旦判定 `m:m` 且合并行数超出 `max(len(left), len(right))`，默认硬拦截 `join_row_inflation`。
5. **前导零、真零与 AST 安全派生**：`id_cols` 全程保留原始字符串（如 `"007"`、`"PV-007"`）；缺失集合严格不包含 `"0"` / `0.0`；`derive` 表达式经 `ast.parse(..., mode="eval")` 静态白名单校验，仅允许基本算术与白名单数学函数。

## 2. 六类标准统计预设（`analyses[]`）

| 预设 (`preset`) | 支持方法与输出指标 | 关键稳健性机制 |
| --- | --- | --- |
| `describe` | `n`、缺失数、`mean`/`sd`/`median`/`q1`/`q3`/`iqr`/`min`/`max`、95% CI，支持 `by` 分组 | 精确区分真零 `0` 与缺失 |
| `group_compare` | 2 组：`welch_t` / `student_t` / `mann_whitney`（+ Hedges' g / rank-biserial r）；k 组：`anova` / `welch_anova` / `kruskal` | k 组自动输出 Holm-Bonferroni 校正两两事后检验 `posthoc_holm` |
| `paired_compare` | `paired_t` / `wilcoxon`（+ Cohen's dz、95% CI），支持宽表与长表 | **严格按受试者/器件主键配对，严禁按行号对齐**；同步报告完整配对差与两时点全样本边缘均值差 |
| `correlation` | `pearson` / `spearman` | 输出精确 Fisher-z 变换 95% 置信区间 |
| `ols` | 单/多元线性回归（系数、SE、t、p、95% CI、R²、adj-R²、F） | 同步输出 **HC3 稳健标准误**、**Cook's D > 4/n** 剔除重拟合与 **Ramsey RESET-2** 设定检验 |
| `categorical` | `fisher` / `chi_square` + Cramér's V + 2×2 OR & RD（95% CI） | 零边际/零频格或期望频数 `< 1` 时触发安全停估（`estimation_stopped: true`），严禁输出 `NaN`/`Inf` |

## 3. 图-检验同源绑定与双轨敏感性

- **成员清单落盘**：每项检验落盘实际纳入主键列表 `included_keys` 至 `analysis_members.json` 与 `metrics.json`。
- **同源绑定**：所有推断图通过 `analysis_id` 严格只绘制对应检验的 `included_keys`（例如缺退火后测值的 `PV-009` 绝不会出现在配对斜率图中）；描述图在副标题与清单中显式标明总体（如 `analytic_cohort`）与 `n`。
- **双轨对照**：主分析保留真实极值，敏感性分析自动对连续结局施加 `1.5×IQR` 围栏并比对结论方向与显著性是否稳健。

## 4. 已知边界

- `ols` 要求设计矩阵满秩且样本量 `n > p + 1`；若存在完全共线性会显式报错而不输出病态系数。
- 当环境缺少 `scipy` 时，分布尾概率采用内置高精度正态/Cornish-Fisher 近似回退，极端小自由度下尾概率可能与 `scipy` 存在轻微尾差。
