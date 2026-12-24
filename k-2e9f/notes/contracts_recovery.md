# 输出契约、沙盒隔离与独立核验（`pv-cell-clean`）

## 1. 三目录隔离与早期检查点

- `/input` 绝对只读；`/app/work` 存放 `profile.json`、`starter_spec.json`、`checkpoint.json`（`init` 阶段先落盘 `partial` 检查点）与 `verify_report.json`；`/app/output` 仅放洁净交付物。
- `spec` 与 `build` 会拒绝带有 `"review_required": true` 的未审校 `starter_spec.json`，防止盲跑默认配置。
- 动态解析 `/input/case.json["output_contract"]`，实算 `deliverables.all_present`，支持自定义主 CSV 文件名与 `allowed_files` 白名单隔离。

## 2. 软告警与硬失败分离

| 类别 | 触发条件 | `status` | 退出码 |
| --- | --- | --- | --- |
| 硬失败 | 缺源表、SQLite 未合并 `-wal`、未审校 `starter_spec`、非法去重策略、零输出行、合同必交文件缺失、`verify` 重算不匹配或去重行序不不变 | `"partial"` | `2` |
| 软告警 | `AMBIGUOUS_DATE`、`unit_conflict_retained`、`soft_out_of_range`、`held_duplicate_conflict`、`true_zero_protected_against_missing_code` | `"completed"`（硬校验全过） | `0` |

## 3. 故障恢复步骤

1. **`unreviewed_starter_spec_forbidden`**：对照 `/app/work/profile.json` 补充 `measurements`、`key_cols` 与 `dedup`，删除 `"review_required": true` 后保存为 `/app/work/spec.json`。
2. **`unit_conflict_retained`**：核对原始单元格单位是否与目标维度冲突（如功率 `W` 与电流 `A`），按实际物理量修正 Spec 中 `target_unit`。
3. **`cleaned_data_mismatch`**：确认未手工修改 `/app/output/cleaned.csv`，重跑 `build` 后执行 `verify`。
