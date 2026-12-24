# 输出契约、沙盒隔离与故障恢复（`pv-label-refine`）

## 1. 三目录严格隔离

- `/input`：**绝对只读**，严禁写入、重命名或修改任何文件。
- `/app/work`：存放草稿检查点（`inspect.json`、`plan.json`、`edit_prompt.txt`、`crops/*_3x.png`、`svg_observations.json`、`candidate.png`）。
- `/app/output`：仅保留洁净交付物，默认包含合同要求的最终成图、`labels_check.json`、`result.json`，以及无白名单限制时附带的 `report.md` 与 `reproduce.py`。

## 2. 动态 `output_contract` 与 `allowed_files` 处理

1. `result.json` 动态读取 `/input/case.json["output_contract"]`，原样保留 `case_id`。
2. 兼容 `required_files` / `files` / `deliverables` 等常见键名以及 `terms.json` / `glossary.json` / `terms.csv` 别名。
3. `deliverables.all_present` 通过逐个检查 `/app/output/<file>` 存在且字节数 `> 0` 实时计算，严禁硬编码 `True`。
4. 若合同显式提供 `allowed_files` 白名单，`report.md`、`reproduce.py`（或白名单外文件）自动留在 `/app/work`，确保 `/app/output` 零越界文件。

## 3. 软告警与硬失败分离

| 类别 | 触发条件 | `status` | 退出码 |
| --- | --- | --- | --- |
| 硬失败 | 缺原图或候选图、损坏不可读、宽高比偏差 `>5%`、`grid_corr < 0.88`、`color_cos < 0.95`、标签实读不符/漏译/删限定语、上下标被压平、必交文件缺失 | `"partial"` | `2` |
| 软告警 | 宽高比 `<=5%` 微漂移已重采样、缺 Pillow 启用纯标准库 PNG、`capability_scope` 提示、双语未回显英文原文 | `"completed"`（若硬校验全过） | `0` |

## 4. 常见故障恢复步骤

1. **`glossary_translation_incomplete`**：检查 `plan.json` 中 `missing_terms`，在 `edits` 内补齐全部中文译文后重跑 `plan`。
2. **`qualifier_dropped`**：核对 `dropped_qualifiers`，恢复 `n = ...`、`± ...%`、`380 K`、`AM 1.5G` 等实验限定语。
3. **`structural_drift_grid_corr`**：检查候选图是否被原生修图重绘了曲线或坐标轴；缩小编辑提示词范围并核对 `bbox` 坐标是否覆盖编辑区。
4. **`sub_superscript_mismatch`**：确认 `observations.json` 与重绘图中的 `CO₂`、`mA/cm²`、`cm⁻²` 使用真实上下标字符而非普通 ASCII 数字。
