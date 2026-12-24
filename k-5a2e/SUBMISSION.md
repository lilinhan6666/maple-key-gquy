# `pv-stat-audit` 作品说明

## 一、好任务

光伏薄膜与光电材料表征数据分析（如多批次钙钛矿器件不同退火温区 `300 K`/`350 K`/`380 K` 的 `PCE (%)` 比较、封装前后配对衰减、工艺配方编号 `1/2/3` 分组分析与 `Voc`/`Jsc` 多元线性回归）常见五类方法学风险：（1）先做派生或删清洗再看数据，掩盖原始列中的缺失、脏数字串、精确重复与极端离群点；（2）把工艺配方编号或批次码 `1/2/3` 误当连续数值投入线性回归或 Pearson 相关，得出毫无物理意义的“斜率”；（3）未提供确认性计划时把探索性筛选包装成验证性显著结果，或遇到零方差/稀疏列联表时吐出 `NaN`/`Inf`；（4）手工删去精确重复却不提供“含重复 vs 去重”敏感性对照；（5）报告与诊断图脱离原始表发生数值漂移，或顶层 `result.json` 缺少赛题合同自定义字段。

## 二、好作品与已知边界

`pv-stat-audit` 采用证据先行 4 命令闭环（`inspect → analyze [--plan] → verify → finalize`）与高内聚三模块设计：

1. **多源只读加载、4 张原始质量账本与低基数整数保护（`lib/ingest_and_quality.py`）**：统一只读兼容多表 CSV/TSV（UTF-8/UTF-16/GB18030）、JSON 记录表与冻结 SQLite 快照（拒非空 `-wal`、`mode=ro&immutable=1`、`PRAGMA query_only=ON`、`set_authorizer` 仅放行 `SELECT`/`WITH`）。任何派生之前先对原始列落盘 4 张独立质量账本（`quality_missing.csv`、`quality_invalid_numeric.csv`、`quality_exact_duplicates.csv`、`quality_outliers.csv` 含 Tukey `1.5×IQR` 与 Modified Z-score `> 3.5`）；自动侦测 `2 <= n_unique <= 6` 的整数编码分组列并硬拦截将其误作连续回归自变量；精确重复默认保留并触发自动去重敏感性重算；派生表达式经 AST 白名单校验。
2. **双模式推理、12+1 标准方法与带指纹可编辑 SVG（`lib/inference_and_svg.py`）**：无 `--plan` 时显式披露 `mode: "auto_exploratory"` 并对全表输出描述统计与初步筛选；带 `--plan` 时支持 12 类标准方法（`welch_t`/`student_t`/`mann_whitney`/`anova`/`welch_anova`/`kruskal`+Holm 事后、`paired_t`/`wilcoxon`、`pearson`/`spearman`+Fisher-z CI、`chi_square`/`fisher`+OR/RD）与完整诊断 `ols`（单/多元、HC3 稳健 SE/CI、残差 Shapiro-Wilk/Jarque-Bera 正态性、Cook's D `> 4/n` 重拟合、Ramsey RESET-2）；零方差与稀疏零频格诚实停估（`estimation_stopped: true`）；纯矢量生成可编辑 `diagnostics/*.svg` 并嵌入 16 位 `data-fingerprint`。
3. **单源报告、独立重算 `verify` 与原子 `finalize`（`lib/report_verify_finalize.py`）**：输出自然语言 + Markdown 表格 `report.md`（零原始 Python `dict` 倾倒，逐项列明原单位估计与 95% CI、效应量与方向、统计量/df、原始与校正 p、未验证前提与局限）、`descriptives.csv`、`posthoc.csv`、`assumptions.json` 与 `reproduce.py`；`verify` 直接回读 `/input` 原始表重算关键统计量并比对 SVG 指纹防漂移；`finalize` 通过临时文件原子替换将任意自定义 `output_contract` 顶层字段覆写到 `result.json` 并终检。

**已知边界**：（1）回归要求设计矩阵满秩且样本量 `n > p + 1`；（2）当缺失 `scipy` 时自动回退内置 Jarque-Bera 与分布近似，极端小自由度下尾概率略有近似误差。

## 三、好效果

> **声明**：以上及下表全部为离线自建光伏合成样例与故障注入的实测结果，非官方隐藏案分。

在本地 Python 3.14 离线环境下，对 `pv-stat-audit` 执行 `--help`、零残留沙盒演示 `sandbox/try_offline.py` 与 `tests/` 全部 6 项多维综合单元及故障注入测试，结果 **6/6 全通过（0 失败、0 跳过）**；沙盒演示一次性跑通 `inspect`、无计划 `auto_exploratory` 模式、带计划 `confirmatory` 模式（含 SQLite `WITH` 查询、精确重复去重敏感性、6 项检验 + 5 幅可编辑诊断 SVG）、`verify` 指纹复算与 `finalize` 顶层字段原子覆盖，包内 0 残留。

| 离线合成测试 / 故障注入用例 | 对应模块与机制 | 实测观测结果 | 判定 |
| --- | --- | --- | --- |
| 4 张原始质量账本 + 低基数整数编码回归拦截 | `audit_raw_table_quality` / OLS | 检出缺失/脏串/重复/离群点；`recipe_code` 入 OLS 报 `low_cardinality_integer_group_used_as_continuous` | 通过/拦截 |
| JSON 表 + 冻结 SQLite `WITH` + 未合并 WAL 注入 | `ingest_and_quality.py` | `WITH` 查询与 `auto_exploratory` 通过；非空 `-wal` 被拒 | 通过/拦截 |
| AST 不安全派生拦截 + 精确重复去重敏感性 | `execute_analysis_core` | 拦截 `__import__`；含重复 `n=7` 与去重 `n=6` 双轨输出 | 拦截/通过 |
| 全部 12 类方法 + OLS（HC3/残差正态/Cook's D/RESET-2） | `run_confirmatory_test` | 13 类方法全通过，Cook's D 精准定位 `PV-099` 并重拟合 | 通过 |
| 零方差分组与 2×2 稀疏零频格诚实停估 | `run_confirmatory_test` | 均返回 `estimation_stopped=true`，零 `NaN`/`Inf` | 拦截 |
| `verify` 拦截指标篡改与 SVG 指纹篡改 + `finalize` | `stat_audit_cli.py` | 同步捕获 `metric_drift` 与 `svg_fingerprint_mismatch`；缺顶层字段退 2、原子覆盖后退 0 | 拦截/通过 |
