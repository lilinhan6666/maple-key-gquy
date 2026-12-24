# 多源只读接入、重算核验与原子终结（`pv-stat-audit`）

## 1. 只读接入红线与目录隔离

- `/input` 绝对只读：支持多表 CSV/TSV（UTF-8/UTF-8-SIG/UTF-16/GB18030）、JSON 记录表与冻结 SQLite 快照（拒非空 `-wal`，以 `mode=ro&immutable=1` + `PRAGMA query_only=ON` + `set_authorizer` 白名单仅放行只读 `SELECT`/`WITH`）。
- `/app/work` 存放 `inspect.json`、`verify_report.json` 及受白名单过滤的文件；`/app/output` 存放洁净交付包（`metrics.json`、`report.md`、`descriptives.csv`、`posthoc.csv`、`assumptions.json`、4 张 `quality_*.csv`、`diagnostics/*.svg`、`reproduce.py`、`result.json`）。

## 2. 独立重算 `verify`

- `verify` 直接回读 `/input` 原始表，重跑全部质量检查、派生与统计计算，逐项比对 `metrics.json` 中的 `n`、`estimate`、`stat`、`p_value`、`r2`（容差 `1e-4`）以及每个 `diagnostics/*.svg` 根节点的 `data-fingerprint`。任何篡改或过时图件均触发 `exit 2` 与 `status: "partial"`。

## 3. `finalize` 原子契约覆盖

- 当赛题 `case.json["output_contract"]` 要求在 `result.json` 顶层输出特定自定义字段（如 `primary_p_value`、`decision_label`、`cohort_n`）时，`finalize` 从 `output_contract.top_level_fields` 与 `--custom-fields <json>` 读取键值，先写入 `.result.json.tmp` 再原子 `replace` 覆盖 `result.json`，同时实时校核 `required_fields` 与 `required_files`。
