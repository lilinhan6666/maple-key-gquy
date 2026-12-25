---
name: pv-stat-audit
description: 证据先行科研统计分析与结果解读：5份可核验表（缺测留空不填零）、4独立质量台账、13+方法与全列探索初筛、可编辑SVG诊断图、原始重算核验与开放契约门禁终结。
---

# `pv-stat-audit` · 科研统计分析与结果解读

证据先行 4 命令闭环（`inspect → analyze → verify → finalize`）：只读接入多表 CSV/TSV/JSON 与冻结 SQLite，落盘 5 份可核验 CSV、4 项原始质量台账、`assumptions.json`、`analysis_evidence.json`、`figures/*.svg` 与 `report.md`，并用 `verify` 独立重算防漂移。

## 一、四步闭环与开放契约门禁（64 轮 / 900 秒）

| 阶段 | 核心任务 | 建议预算 | 关键产物 |
| --- | --- | --- | --- |
| 1. `inspect` | 只读扫描表结构、列角色与低基数整数列（恒 `exit 0`） | 1–5 轮 / ≤60s | `inspect_digest.md`, `plan.starter.json`, `inspect.json` |
| 2. `analyze` | 无 `--plan` 时优先执行 `case.json` 内嵌计划，否则跑全连续列 `auto_exploratory` | 6–38 轮 / ≤480s | 5 张 CSV、4 质量台账、`assumptions.json`、`analysis_evidence.json`、`figures/*.svg`、`report.md`、`result.json` |
| 3. `verify` | 回读 `/input` 原始表重算统计量、缺测未填零与 SVG `data-fingerprint` | 39–52 轮 / ≤220s | `/app/work/verify_report.json` |
| 4. `finalize` | 传入 `--finalize-values` 原子叠加自定义顶层契约字段并核验通过 | 53–58 轮 / ≤80s | `/app/output/result.json`（`contract_valid: true`） |

> **收口门禁**：`analyze` 结束后必须检查 `/app/output/result.json` 中的 `contract_valid` 与 `needs_agent_mapping`。只要 `contract_valid` 为 `false` 或 `needs_agent_mapping` 非空，必须整理待映射字段并执行 `finalize --finalize-values` 直到 `contract_valid: true` 与 `status: "completed"`，严禁未完成映射就结束任务。

## 二、标准命令块

```sh
PKG=/skills/weekly-skill
[ -d "$PKG/scripts" ] || PKG=.
python3 -B "$PKG/scripts/stat_audit_cli.py" inspect --input-dir /input --work-dir /app/work
python3 -B "$PKG/scripts/stat_audit_cli.py" analyze --input-dir /input --work-dir /app/work --output-dir /app/output --plan /app/work/plan.json
python3 -B "$PKG/scripts/stat_audit_cli.py" verify --input-dir /input --work-dir /app/work --output-dir /app/output --plan /app/work/plan.json
python3 -B "$PKG/scripts/stat_audit_cli.py" finalize --input-dir /input --output-dir /app/output --finalize-values /app/work/contract_values.json
```

省略 `--plan` 可直接触发 `case.json` 内嵌计划或全连续列（最多前 20 列 + 核心相关 + Holm 校正）探索初筛；支持同一 `/app/output/` 安全覆写重跑，也可在 `analyze` 中直接附加 `--finalize-values`。

## 三、最小 JSON 配置骨架（`/app/work/plan.json`）

```json
{
  "sources": {"main": {"path": "dataset.csv"}},
  "column_roles": {"class_code": "categorical", "sample_id": "identifier"},
  "derive": [
    {"table": "main", "name": "delta", "expr": "post_val - pre_val"},
    {"table": "main", "name": "age_bin", "type": "bin", "source": "age", "bins": [0, 28, 9999], "labels": ["early", "mature"]},
    {"table": "main", "name": "xy_ratio", "type": "ratio", "numerator": "x1", "denominator": "x2"}
  ],
  "tests": [
    {"id": "q1_desc", "table": "main", "method": "describe", "value_col": "outcome", "group_col": "group"},
    {"id": "q2_auto", "table": "main", "method": "auto", "value_col": "outcome", "group_col": "class_code"},
    {"id": "q3_pair", "table": "main", "method": "paired_t", "pre_col": "pre_val", "post_col": "post_val"},
    {"id": "q4_corr", "table": "main", "method": "spearman", "x": "x1", "y": "outcome"},
    {"id": "q5_rxc", "table": "main", "method": "chi_square", "row_col": "group", "col_col": "age_bin"},
    {"id": "q6_ols", "table": "main", "method": "ols", "y": "outcome", "x": ["x1", "age"], "where": {"age": {">=": 7}}}
  ]
}
```

## 四、5 份可核验表、4 独立质量台账与 13+ 方法

- **5 份核心表 + 4 独立质量台账**：`raw_snapshot.csv`（原表快照）、`cleaned.csv`（缺测与非法数字严格留空 `""`，真零保留）、`row_quality.csv`（含 4 独立明细表 `quality_missing.csv`、`quality_invalid_numeric.csv`、`quality_exact_duplicates.csv`、`quality_outliers.csv`）、`descriptives.csv`、`posthoc.csv`（`k>=3` Holm 两两对照）。
- **13+ 方法与容错隔离**：支持 `describe`、`auto`、`welch_t`、`student_t`、`mann_whitney`、`anova`、`welch_anova`、`kruskal`、`paired_t`/`wilcoxon`（可省 `id_col` 按行号配对，全零差值安全停估）、`pearson`/`spearman`、`chi_square`（任意 `r×c` + Cramér's V）/ `fisher`、`ols`（HC3 SE/CI + Cook's D `>4/n` 重拟合 + RESET-2）。单条测试异常仅对该条返回 `estimation_stopped: true`，绝不牵连其余检验与 5 表落盘。

## 五、统计解读红线与 SQLite 只读边界

1. **严禁背诵公开数据集数值**：无论输入是否类似 Wine/Iris/Concrete/UCI 等经典表，所有 `n`、均值、统计量、p 值、效应量与 CI 必须 100% 来自脚本对 `/input` 的实算输出。
2. **列角色分级保护**：仅对 `column_roles` 显式声明的 `categorical`/`categorical_coded`/`group`/`identifier` 或明显类别码列名（`class`/`group`/`category`/`cluster`/`code`/`label`/`type`/`species`/`cultivar`）在 `ols`/相关中硬拦截；低基数整数实验量（如龄期/剂量/温度）正常建模并记 `low_cardinality_integer_predictor_advisory`。
3. **缺测留空与重复双轨**：严禁将缺测填 `0`；精确重复默认保留并基于清洗表自动附去重敏感性对照。
4. **统计解读规范**：相关/回归不等于因果；`p >= 0.05` 仅说明未检出差异而非证明相等；核心结论须同列原单位估计、95% CI、效应量与方向、校正 p 值及局限；零方差或稀疏表诚实停估。
5. **SQLite 只读安全边界**：一律以 `mode=ro&immutable=1` + `PRAGMA query_only=ON` + 白名单授权打开，仅放行 `SELECT`/`WITH`/只读 `PRAGMA`，遇未合并 `-wal` 立即拒绝。

## 六、常见故障与恢复动作

| 现象 / 标记 | 类型 | 处理动作 |
| --- | --- | --- |
| `contract_valid: false` + `needs_agent_mapping` 非空 | 契约未收口 | 按 `analysis_evidence.json` 填写 `/app/work/contract_values.json` 后跑 `finalize --finalize-values` |
| `estimation_stopped: true`（如缺列、零方差、类别码进 OLS） | 单测试隔离 | 其余检验与 5 表正常产出；修正该条 `method`/`column_roles` 后覆写重跑 |
| `low_cardinality_integer_predictor_advisory` | 软提醒 (`warnings[]`) | 核对整数列语义：确为实验连续量则保留，确为类别码则加进 `column_roles` |
| `missing_imputed_in_cleaned` / `metric_drift` / `svg_fingerprint_mismatch` | 核验失败 (`exit 2`) | 重跑 `analyze` 从 `/input` 单源重算全部产物，禁止手改数值 |

详见 [methodology.md](notes/methodology.md) 与 [contracts_recovery.md](notes/contracts_recovery.md)。
