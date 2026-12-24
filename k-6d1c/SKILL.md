---
name: pv-study-flow
description: 科研多步骤数据分析流水线：只读多编码CSV/冻结SQLite接入、双源镜像核对、6类统计推断、图-检验成员同源绑定与防篡改重算审计。
---

# `pv-study-flow` · 科研多步骤数据分析

以极薄 CLI（`scan → run → audit`）驱动完整科研统计流水线：只读接入 UTF-8/UTF-16/GB18030 CSV/TSV 与冻结 SQLite（`mode=ro&immutable=1` + `query_only` + 白名单授权，拒未合并 WAL），防多对多联表样本量膨胀、逐笔记录排除账本 `exclusions.json`、保留前导零 ID 与真零 `0`、AST 安全派生列、6 类标准统计预设（主分析留极值 + `1.5×IQR` 敏感性双轨）、图-检验成员强制同源绑定与无哈希依赖的原表独立重算审计。

## 一、三步工作流（64 轮 / 900 秒预算分配）

| 阶段 | 目标 | 预算 | 关键产物 |
| --- | --- | --- | --- |
| 1. `scan` | 只读探测 CSV/TSV 编码与列结构、冻结 SQLite 表与合同字段 | 1–6 轮 / ≤60s | `/app/work/scan.json` |
| 2. `run` | 执行清洗、镜像核对、AST 派生、6 类统计与成员同源绘图，单源回填报告 | 7–38 轮 / ≤500s | `metrics.json`, `exclusions.json`, `report.md`, `reproduce.py`, `result.json` |
| 3. `audit` | 直接回读 `/input` 原始表独立重算，拦截篡改 p 值、错 CI 半宽与图-检验脱节 | 39–56 轮 / ≤280s | `/app/work/audit_report.json` |

## 二、标准命令块

```sh
PKG=/skills/weekly-skill
[ -d "$PKG/scripts" ] || PKG=.
python3 -B "$PKG/scripts/study_flow_cli.py" scan --input-dir /input --work-dir /app/work
python3 -B "$PKG/scripts/study_flow_cli.py" run --input-dir /input --work-dir /app/work --output-dir /app/output --config /app/work/study.json
python3 -B "$PKG/scripts/study_flow_cli.py" audit --input-dir /input --work-dir /app/work --output-dir /app/output --config /app/work/study.json --no-hash-check
```

## 三、最小 JSON 配置骨架（直接照抄写入 `/app/work/study.json`）

```json
{
  "title": "钙钛矿光伏薄膜退火工艺表征统计分析",
  "research_question": "380 K 退火与封装处理是否显著提升器件 PCE (%) 与稳定性？",
  "id_col": "device_id",
  "id_cols": ["device_id"],
  "numeric_cols": ["pce_pre", "pce_post", "voc", "jsc", "ff", "anneal_k"],
  "required_cols": ["group", "voc", "jsc"],
  "primary_source": {"kind": "csv", "path": "pv_devices.csv"},
  "mirror_source": {"kind": "sqlite", "path": "pv_snapshot.sqlite", "table": "pv_devices"},
  "derive": [{"name": "pce_gain", "kind": "diff", "a": "pce_post", "b": "pce_pre"}],
  "analyses": [
    {"id": "a_grp", "preset": "group_compare", "method": "welch_t", "value_col": "pce_post", "group_col": "group"},
    {"id": "a_pair", "preset": "paired_compare", "method": "paired_t", "id_col": "device_id", "pre_col": "pce_pre", "post_col": "pce_post"},
    {"id": "a_ols", "preset": "ols", "y": "pce_post", "x": ["voc", "jsc", "anneal_k"]},
    {"id": "a_cat", "preset": "categorical", "method": "fisher", "row_col": "group", "col_col": "pass_t80"}
  ],
  "plots": [
    {"id": "p_pair", "kind": "paired_slope", "analysis_id": "a_pair", "pre_col": "pce_pre", "post_col": "pce_post", "filename": "paired_pce.png"},
    {"id": "p_grp", "kind": "violin", "analysis_id": "a_grp", "group_col": "group", "value_col": "pce_post", "filename": "group_pce.png"}
  ]
}
```

## 四、六类统计预设与软/硬失败降级表

- **标准预设（`analyses[].preset`）**：`describe`、`group_compare`（`welch_t`/`student_t`/`mann_whitney`/`anova`/`welch_anova`/`kruskal` + Holm 事后）、`paired_compare`（`paired_t`/`wilcoxon`）、`correlation`（`pearson`/`spearman` + Fisher-z CI）、`ols`（经典 SE + HC3 + Cook's D `>4/n` 重拟合 + RESET-2）、`categorical`（`fisher`/`chi_square` + OR/RD + 稀疏停估）。
- **严格配对与镜像红线**：`paired_compare` 强制按主键 `id_col` 配对（严禁按行号对齐）并分别报告完整配对差与两时点边缘均值差；双源镜像仅交叉核对绝不拼接翻倍 `n`。
- **双轨敏感性与图-检验绑定**：主分析保留极值、敏感性分析自动跑 `1.5×IQR` 围栏对照；推断图通过 `analysis_id` 严格只绘该检验实际纳入的 `included_keys`。
- **软提醒不降级**：日期歧义原样保留、软越界告警、镜像微小格式差异、缺可选 `matplotlib`（合同未要求 PNG 时）一律记入 `warnings[]`，不误标 `partial`。

| 故障现象 | 判定类型 | 恢复动作 |
| --- | --- | --- |
| `unmerged_wal_detected` / `join_row_inflation` / `unsafe_derive_ast` | 硬失败 (`exit 2`) | 合并 SQLite WAL、修正多对多联表主键或改用安全算式 |
| `metric_tamper_or_drift` / `ci_halfwidth_mismatch` / `cohort_denominator_mismatch` | 硬失败 (`exit 2`) | 重跑 `run` 单源回填 `metrics.json` 与 `report.md` |
| `plot_test_member_mismatch` | 硬失败 (`exit 2`) | 强制在 `plots[]` 中绑定对应 `analysis_id` 重新绘图 |
| `ambiguous_date_preserved_verbatim` / `soft_out_of_range` / `mirror_discrepancy` | 软告警 (`warnings[]`) | 原样保留并在报告说明，校验通过保持 `completed` |

详细统计方法与边界见 [methodology.md](notes/methodology.md)，契约与审计规则见 [contracts_recovery.md](notes/contracts_recovery.md)。
