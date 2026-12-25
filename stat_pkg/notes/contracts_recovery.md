# 多源只读接入、开放契约门禁与原子终结（`pv-stat-audit`）

## 1. 只读接入红线与目录隔离

- `/input` 绝对只读：支持多表 CSV/TSV（UTF-8/UTF-8-SIG/UTF-16/GB18030）、JSON 记录表与冻结 SQLite 快照（拒非空 `-wal`，以 `mode=ro&immutable=1` + `PRAGMA query_only=ON` + `set_authorizer` 白名单仅放行只读 `SELECT`/`WITH`/白名单 `PRAGMA`）。
- 仅当 `output_contract["allowed_files"]` 为非空列表时才启用白名单分流（非白名单文件写入 `/app/work`）；开放契约下全量产物（5 张 CSV、4 张质量明细表、`assumptions.json`、`analysis_evidence.json`、`metrics.json`、`figures/*.svg`、`report.md`、`reproduce.py`、`result.json`）均直接落盘 `/app/output/`。

## 2. 开放契约 `contract_valid` 与 `needs_agent_mapping` 门禁

- 无论 `analyze` 是否传入 `--finalize-values`，`deliver_analysis_outputs()` 一律解析 `case.json["output_contract"]`（同时兼容嵌套 `{key: {type: "path", required: true, value: "..."}}` 路径项、非路径必填顶层字段以及传统 `required_files`/`required_fields`）。
- 若存在尚未映射的必填顶层字段，`result.json` 必须如实写出 `contract_valid: false` 与 `needs_agent_mapping: [...]`，提示 Agent 在核对证据表后执行 `finalize --finalize-values <contract_values.json>` 完成映射，绝不在映射完成前伪报 `contract_valid: true` 诱导早停。

## 3. 独立重算 `verify` 与原子 `finalize`

- `verify` 直接回读 `/input` 原始表重跑质量审计与统计计算，逐项比对 `n`/`estimate`/`stat`/`p_value`/`r2`（容差 `1e-4`）、核验 `cleaned.csv` 缺测未填零以及 `figures/*.svg` 的 `data-fingerprint`。
- `finalize` 原子叠加 `--finalize-values`（及兼容 `--custom-fields`）至 `result.json` 顶层，清除陈旧待映射告警并实时复核 `all_present`、`needs_agent_mapping` 与 `contract_valid`；支持同一 `/app/output/` 目录安全覆写重跑。
