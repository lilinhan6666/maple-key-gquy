# `pv-cell-clean` 作品说明

## 一、好任务

光伏薄膜与光电材料表征原始台账（如钙钛矿电池批号 `000`/`007`、20 位晶圆追溯流水号、退火温控 `380.0 ± 2.5 K`、光功率 `1.20×10⁻³ mW` vs `1.50 MW`、漏电流真零 `0 mA`、截尾检出限 `<0.05 mW`、性能区间 `22.5-24.0%` 与多来源重复登记）在进入统计建模前极易被常规脚本“静默污染”。

典型高危失真包括：（1）读表时提前转浮点导致 16+ 位长流水号丢精度、`"000"` 被塌缩为 `"0"`；（2）粗暴调用 NFKC 兼容折叠把 `CO₂`、`mA/cm²`、`10⁻³` 压平成普通字符；（3）把实测真零 `0` 混同缺失码 `-999`，或把 `<LOD`/`ND` 强行插补成点估计、把区间塌缩为中点；（4）浮点换算单位丢失末位有效零、混淆 `mW` 与 `MW`，甚至把 `273.15` 仿射偏移错误加到 `± 2.5 K` 的误差宽度上；（5）按输入行序决定去重胜出者，导致重排样本行序后得到完全不同的清洗结果。

## 二、好作品与已知边界

`pv-cell-clean` 采用声明式单核闭环（`init → spec → build → verify`）与纯标准库三模块架构：

1. **字符串首读、五态分离与 `Decimal` 有理数单位换算（`lib/profile_and_parse.py`）**：只读支持 UTF-8/UTF-8-SIG/UTF-16/GB18030 分隔表与冻结只读 SQLite（拦截未合并 `-wal` + `query_only` + 白名单授权）；`init` 先产出画像、`starter_spec.json`（带 `review_required: true` 阻断盲跑）与早期 `partial` 检查点。文本卫生清理 BOM、零宽字符与全角 ASCII 但严守上下标不折叠；五态分离精确区分 `valid`/`valid_pm`、`blank_missing`、`invalid_sentinel`、`non_detect`（`ND`）和 `censored_lt`/`censored_gt`（主列置空，仅写换算后的 `*_bound`）；内置真零防误抹守卫，即使规则误含 `"0"` 也保护实测真零并记 `warnings[]`。单位换算采用 `Fraction` + `Decimal` 精确可逆校验，严格区分 `mW ≠ MW`、支持排版科学计数法与幂次单位（`m²`/`cm⁻²`/`mA/cm²`）、保留末位有效零；区间输出 `*_low`/`*_high` 不塌缩中点，K/°C 转换通过 `is_delta=True` 确保误差宽度绝不叠加 `273.15`；无歧义日期规整为 `YYYY-MM-DD`，歧义日期保留原串并标 `AMBIGUOUS_DATE`。
2. **四策略确定性去重与双账本追溯（`lib/dedup_and_build.py`）**：支持 `exact`、`most_complete`（按有效字段数 + 规范内容 SHA-256 平局裁决，打乱行序 100% 一致）、`authority`（权威列优先）与 `hold`（冲突全留绝不拼接），全量输出行级去向表 `row_lineage.csv` 与单元格级修改账本 `cell_changes.csv`。
3. **软告警分离与独立反序核验（`lib/verify_and_deliver.py`）**：将 `AMBIGUOUS_DATE`、`unit_conflict_retained`、`soft_out_of_range`、`held_duplicate_conflict` 与真零保护记入 `warnings[]` 而不误标 `partial`；`verify` 从 `/input` 原始表重算比对输出 CSV 并实测反转输入行序的不变性；动态适配 `output_contract`、`allowed_files` 与 `reproduce.py`。

**已知边界**：（1）当前内置单位表覆盖光伏与光电表征常见物理量纲（功率、电流、电压、长度、面积、面密度、电流密度、辐照度、温度、百分比），自定义冷门复合量纲会在冲突时保留原值并记入 `unit_conflict_retained` 软告警；（2）无年份或非公历日期字符串将原样保留并标记 `unparsed_date`。

## 三、好效果

> **声明**：以上及下表全部为离线自建光伏合成样例与故障注入的实测结果，非官方隐藏案分。

在本地 Python 3.14 纯标准库离线环境下，对 `pv-cell-clean` 执行 `--help`、零残留沙盒演示 `sandbox/try_offline.py` 与 `tests/` 全部 10 项单元及故障注入测试，结果 **10/10 全通过（0 失败、0 跳过）**；沙盒演示完整跑通 `init → spec → build → verify` 闭环，包含 20 位长流水号、`"000"` 前导零、真零保护、排版科学计数法、`380.0 ± 2.5 K → 106.85 ± 2.5 °C`、`<0.05 mW` 截尾限、区间保真与 `most_complete` 确定性去重，包内 0 残留。

| 离线合成测试 / 故障注入用例 | 对应模块与机制 | 实测观测结果 | 判定 |
| --- | --- | --- | --- |
| BOM / 零宽 / 全角 ASCII 修复且不折叠上下标 | `repair_text_hygiene` | `ＰＶ-007\u200b CO₂ 10⁻³ mA/cm²` → `PV-007 CO₂ 10⁻³ mA/cm²` | 通过 |
| `mW` vs `MW`、幂次单位与排版科学计数末位零 | `convert_decimal_unit` | `1.20×10⁻³ mW` → `0.00000120 W`；`25.40 mA/cm²` → `254.0 A/m²` | 通过 |
| K/°C 仿射不偏误差宽度 + 区间不塌缩中点 | `parse_five_state_measurement` | `380.0 ± 2.5 K` → `106.85 ± 2.5 °C`；区间写 `low=22.5, high=24.0` | 通过 |
| 五态分离 + 误把 `"0"` 写进缺失码的真零守卫 | `parse_five_state_measurement` | `0 mW` 仍为 `valid` 并记软告警；`<0.05 mW` 主列置空写 `bound` | 通过/保护 |
| `most_complete` 同分平局反序行序不变性 | `clean_rows_and_deduplicate` | 正序与逆序输入输出 100% 逐格一致，保留 20 位长 ID | 通过 |
| `authority` / `hold` / `exact` + `"000" ≠ "0"` | `clean_rows_and_deduplicate` | 区分 `"000"` 与 `"0"`；`hold`/`exact` 冲突行全留不拼接 | 通过 |
| 冻结 SQLite 未合并 `-wal` 与盲跑 starter 注入 | `cell_clean_cli.py` | 未合并 `-wal` 报 `unmerged_wal_detected`；盲跑 starter 退出码 `2` | 拦截 |
| 篡改 `cleaned.csv` 触发 `verify` 重算拦截 | `verify_cleaned_against_raw` | 检出 `cleaned_data_mismatch`，CLI 退出码 `2` | 拦截 |
| GB18030 / UTF-16 多编码 + `allowed_files` 隔离 | `cell_clean_cli.py build` | 多编码无损读取，白名单外 `report.md` 自动留存 `work` | 通过 |
