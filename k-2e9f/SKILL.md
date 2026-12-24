---
name: pv-cell-clean
description: 科研数据清洗与处理：字符串首读、五态分离与真零守卫、Decimal可逆SI单位换算、日期歧义保护、四策略确定性去重与独立重算核验。
---

# `pv-cell-clean` · 科研数据清洗与处理

声明式单核闭环（`init → spec → build → verify`）：只读画像多编码 CSV/TSV 与冻结 SQLite，字符串首读保留 16+ 位长 ID 与前导零（`000 ≠ 0`），严守五态分离与实测真零防误抹，`Decimal` 有理数可逆 SI 换算（`mW ≠ MW`、保留 `±` 与区间双分量、K/°C 偏移绝不加到 `±` 误差宽度），4 种确定性去重策略并输出行级去向表、单元格变更账本与独立复算核验。

## 一、四步工作流（64 轮 / 900 秒预算分配）

| 阶段 | 目标 | 预算 | 关键产物 |
| --- | --- | --- | --- |
| 1. `init` | 只读画像多编码 CSV/TSV 或冻结 SQLite，写出字段画像、草稿 Spec 与早期 `partial` 检查点 | 1–6 轮 / ≤60s | `/app/work/profile.json`, `starter_spec.json` |
| 2. `spec` | 人工/智能体审校 Spec（删去 `review_required`）并静态校验，严禁盲跑 starter | 7–16 轮 / ≤120s | `/app/work/spec.json` |
| 3. `build` | 执行五态清洗、单位换算、日期规整与四策略去重，产出干净数据与双账本 | 17–42 轮 / ≤480s | `cleaned.csv`, `row_lineage.csv`, `cell_changes.csv`, `report.md`, `result.json` |
| 4. `verify` | 从 `/input` 原始表独立重算并核验反序行序不变性 | 43–56 轮 / ≤180s | `/app/work/verify_report.json` |

## 二、标准命令块

```sh
PKG=/skills/weekly-skill
[ -d "$PKG/scripts" ] || PKG=.
python3 -B "$PKG/scripts/cell_clean_cli.py" init --input-dir /input --work-dir /app/work
python3 -B "$PKG/scripts/cell_clean_cli.py" spec --spec /app/work/spec.json
python3 -B "$PKG/scripts/cell_clean_cli.py" build --input-dir /input --work-dir /app/work --output-dir /app/output --spec /app/work/spec.json
python3 -B "$PKG/scripts/cell_clean_cli.py" verify --input-dir /input --work-dir /app/work --output-dir /app/output --spec /app/work/spec.json
```

## 三、最小 JSON 配置骨架（审校后写入 `/app/work/spec.json`）

```json
{
  "source": {"path": "pv_raw.csv"},
  "key_cols": ["wafer_id", "device_id"],
  "id_cols": ["wafer_id", "device_id", "serial_18d"],
  "date_cols": ["measure_date"],
  "missing_codes": ["-999", "NA", "NULL"],
  "allow_zero_as_missing": false,
  "measurements": [
    {"column": "power_in", "source_unit": "mW", "target_unit": "W"},
    {"column": "anneal_temp", "source_unit": "K", "target_unit": "°C"},
    {"column": "jsc_val", "source_unit": "mA/cm²", "target_unit": "A/m²"},
    {"column": "pce_pct", "source_unit": "%", "target_unit": "%"}
  ],
  "soft_bounds": {"pce_pct": {"min": 0, "max": 35}},
  "dedup": {"strategy": "most_complete"}
}
```

## 四、五态与单位换算核心红线

- **字符串首读与受控卫生**：
  - 保留 `>=16` 位长流水号（如 `20260304000100078912`）与前导零（`"000" ≠ "0"`、`"PV-007"`）。
  - 自动修复并记录 BOM、零宽字符与全角 ASCII，**严禁 NFKC 折叠上下标**（保真 `CO₂`、`mA/cm²`、`10⁻³`）。
- **五态分离与真零守卫**：
  - 严格区分 `valid`/`valid_pm`（含实测真零 `0`/`0.0`/`0 mW`）、`blank_missing`、`invalid_sentinel`（`-999`/`NA`）、`non_detect`（`ND`）和 `censored_lt`/`censored_gt`（`<LOD`/`>ULOQ`）。
  - 截尾限主列置空，仅输出换算后的边界列 `*_bound`，绝不插补或当点估计。
  - 除非显式设 `"allow_zero_as_missing": true`，一律保护实测真零并记入 `warnings[]`。
- **`Decimal` 可逆 SI 换算与区间/`±` 保真**：
  - 严格区分大小写（`mW ≠ MW`、`mA ≠ MA`）、支持排版科学计数法（`1.20×10⁻³ mW`）与幂次单位（`m²`/`cm⁻²`/`mA/cm²`）。
  - 保留末位有效零，并经 `Fraction` 有理数逆运算校验零浮点漂移。
  - 区间保留 `*_low`/`*_high` 绝不塌缩中点；K/°C 仿射偏移绝不加到 `±` 误差宽度（`380.0 ± 2.5 K → 106.85 ± 2.5 °C`）。
- **日期规整与四去重策略**：
  - 无歧义日期规整为 `YYYY-MM-DD`，月/日歧义（如 `03/04/2026`）原样保留并标 `AMBIGUOUS_DATE`。
  - 去重支持 `exact`、`most_complete`（内容哈希平局裁决，打乱行序 100% 一致）、`authority` 与 `hold`（冲突全留绝不拼接）。
  - 全量落盘行级去向表 `row_lineage.csv` 与单元格变更账本 `cell_changes.csv`。

## 五、故障与降级对照表

| 故障现象 | 判定类型 | 恢复动作 |
| --- | --- | --- |
| `unreviewed_starter_spec_forbidden` | 硬失败 (`exit 2`) | 审校 `starter_spec.json`，补全规则并删除 `review_required` 后保存 |
| `unmerged_wal_detected` | 硬失败 (`exit 2`) | 合并 SQLite WAL 日志后再以冻结只读快照接入 |
| `cleaned_data_mismatch` / `dedup_order_invariance_failed` | 硬失败 (`exit 2`) | 重跑 `build` 确保交付 CSV 与确定性去重规则完全一致 |
| `AMBIGUOUS_DATE` / `unit_conflict_retained` / `held_duplicate_conflict` / `true_zero_protected` | 软告警 (`warnings[]`) | 原样保留并在报告追溯，不误将完整交付降级为 `partial` |

方法细节见 [methodology.md](notes/methodology.md)，契约与故障恢复见 [contracts_recovery.md](notes/contracts_recovery.md)。
