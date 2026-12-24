---
name: pv-stat-audit
description: 证据先行科研统计分析与结果解读：原始列4张质量账本、低基数整数编码识别、自动探索与12+1确认性统计方法、可编辑SVG诊断图、重算核验与原子终结。
---

# `pv-stat-audit` · 统计分析与结果解读

证据先行 4 命令闭环（`inspect → analyze [--plan] → verify → finalize`）：只读兼容多表 CSV/TSV/JSON 与冻结 SQLite（`mode=ro&immutable=1` + `query_only` + 白名单授权 + `SELECT`/`WITH`）；在任何派生列之前先产出 4 张原始质量账本（缺失值、无效数字串、精确重复组、Tukey/Modified-Z 离群点），自动拦截把低基数整数编码分组列误作连续回归自变量，精确重复默认保留并附去重敏感性重算。

## 一、四步工作流（64 轮 / 900 秒预算分配）

| 阶段 | 目标 | 预算 | 关键产物 |
| --- | --- | --- | --- |
| 1. `inspect` | 只读扫描多源表结构、列角色与低基数整数编码分组列 | 1–6 轮 / ≤60s | `/app/work/inspect.json` |
| 2. `analyze` | 无 `--plan` 跑 `auto_exploratory`；带 `--plan` 跑 AST 派生与确认性统计 + 可编辑 SVG | 7–38 轮 / ≤480s | `quality_*.csv`, `descriptives.csv`, `posthoc.csv`, `assumptions.json`, `diagnostics/*.svg`, `report.md`, `result.json` |
| 3. `verify` | 从 `/input` 原始表独立重算关键统计量与 SVG `data-fingerprint` 防漂移 | 39–52 轮 / ≤220s | `/app/work/verify_report.json` |
| 4. `finalize` | 原子覆盖自定义 `output_contract` 顶层字段至 `result.json` 并终检 | 53–58 轮 / ≤80s | `/app/output/result.json` |

## 二、标准命令块

```sh
PKG=/skills/weekly-skill
[ -d "$PKG/scripts" ] || PKG=.
python3 -B "$PKG/scripts/stat_audit_cli.py" inspect --input-dir /input --work-dir /app/work
python3 -B "$PKG/scripts/stat_audit_cli.py" analyze --input-dir /input --work-dir /app/work --output-dir /app/output --plan /app/work/plan.json
python3 -B "$PKG/scripts/stat_audit_cli.py" verify --input-dir /input --work-dir /app/work --output-dir /app/output --plan /app/work/plan.json
python3 -B "$PKG/scripts/stat_audit_cli.py" finalize --input-dir /input --output-dir /app/output --custom-fields /app/work/custom.json
```

无 `--plan` 时直接进入显式披露的自动探索模式：

```sh
PKG=/skills/weekly-skill
[ -d "$PKG/scripts" ] || PKG=.
python3 -B "$PKG/scripts/stat_audit_cli.py" analyze --input-dir /input --work-dir /app/work --output-dir /app/output
```

## 三、最小 JSON 配置骨架（确认性计划 `/app/work/plan.json`）

```json
{
  "sources": {
    "pv": {"path": "pv_devices.csv"},
    "meta": {"path": "pv_db.sqlite", "query": "WITH v AS (SELECT * FROM batches) SELECT * FROM v"}
  },
  "derive": [
    {"table": "pv", "name": "pce_gain", "expr": "pce_post - pce_pre"}
  ],
  "tests": [
    {"id": "t_welch", "table": "pv", "method": "welch_t", "value_col": "pce_post", "group_col": "anneal_group", "unit": "%"},
    {"id": "t_kruskal", "table": "pv", "method": "kruskal", "value_col": "pce_post", "group_col": "recipe_code", "unit": "%"},
    {"id": "t_pair", "table": "pv", "method": "paired_t", "id_col": "device_id", "pre_col": "pce_pre", "post_col": "pce_post", "unit": "%"},
    {"id": "t_corr", "table": "pv", "method": "pearson", "x": "voc", "y": "pce_post"},
    {"id": "t_ols", "table": "pv", "method": "ols", "y": "pce_post", "x": ["voc", "jsc"], "unit": "%/unit"},
    {"id": "t_cat", "table": "pv", "method": "fisher", "row_col": "encapsulated", "col_col": "pass_t80"}
  ]
}
```

## 四、支持方法与核心质量护栏

- **4 张原始质量账本（派生前执行）**：
  - `quality_missing.csv`：各列缺失数量、缺失率与样本行号。
  - `quality_invalid_numeric.csv`：数值主导列中非数字脏串（如 `"24.5*"`）。
  - `quality_exact_duplicates.csv`：全列精确重复组；**默认保留精确重复**并自动追加去重敏感性重算对照。
  - `quality_outliers.csv`：同步标注 Tukey `1.5×IQR` 与 Modified Z-score（`> 3.5`）离群点。
- **低基数整数分组列护栏**：
  - 自动侦测 `2 <= n_unique <= 6` 的整数编码列（如 `recipe_code` / `batch_id` 为 `1/2/3`），禁止直接作为连续自变量投入 `ols`/`pearson`/`spearman`。
- **12 类标准检验 + 完整诊断 OLS**：
  - 独立分组：`welch_t`、`student_t`、`mann_whitney`、`anova`、`welch_anova`、`kruskal`（多组自动输出 Holm 校正事后 `posthoc.csv`）。
  - 配对与相关：`paired_t`、`wilcoxon`（按 `id_col` 严格配对）；`pearson`、`spearman`（含 Fisher-z 95% CI）。
  - 分类与回归：`chi_square`、`fisher`（含 2×2 OR/RD 与稀疏表安全停估）；`ols`（单/多元、HC3 稳健 SE/CI、残差正态性检验、Cook's D `> 4/n` 重拟合、Ramsey RESET-2）。
- **报告、诊断图与诚实停估**：
  - `report.md` 采用自然语言 + Markdown 表格（严禁倾倒原始 Python `dict`），逐项给出原单位估计与 95% CI、效应量与方向、统计量/df、原始与校正 p、未验证前提与局限。
  - 每项检验同步输出可编辑矢量 `diagnostics/<id>.svg` 并写入 16 位 `data-fingerprint` 供 `verify` 反查。
  - 零方差或稀疏退化表返回 `estimation_stopped: true`，绝不输出 `NaN`/`Infinity`。

## 五、故障与降级对照表

| 故障现象 | 判定类型 | 恢复动作 |
| --- | --- | --- |
| `low_cardinality_integer_group_used_as_continuous` | 硬失败 (`exit 2`) | 改用 `anova`/`kruskal` 分组检验，或确认连续含义后显式覆写 |
| `unmerged_wal_detected` / `unsafe_derive_ast` | 硬失败 (`exit 2`) | 合并 SQLite WAL 或改用白名单安全算术表达式 |
| `metric_drift` / `svg_fingerprint_mismatch` | 硬失败 (`exit 2`) | 重跑 `analyze` 从单源重新生成指标与诊断 SVG |
| `exact_duplicates_retained_with_dedup_sensitivity` / `auto_exploratory_mode` | 软告警 (`warnings[]`) | 报告透明披露并附去重敏感性对照，保持 `completed` |

统计公式与边界见 [methodology.md](notes/methodology.md)，契约与 `finalize` 规则见 [contracts_recovery.md](notes/contracts_recovery.md)。
