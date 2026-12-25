# 输出契约、沙盒隔离与故障恢复（`pv-label-refine`）

## 1. 三目录职责与洁净 `/app/output/` 规则

- `/input`：**绝对只读**，严禁写入或改名任何文件；`inspect` 同步扫描 `/app/environment/resources.yaml`、`/input/environment/resources.yaml`、`inbox/environment/resources.yaml`、`capability_scope.json`、`terms.json`/`terms.csv`、`font_rules.json` 与 `task.md`。
- `/app/work`：存放全部中间与诊断产物（`inspect.json`、`inspect_digest.md`、`plan.starter.json`、`locked_prompt.txt`、`grid_0_1000.png`、`local_crops/`、`diff_heatmap.png`、`tiles_2x2/`、`crops/*_3x.png`、`repair_prompt_r*.txt`、`report.md`、`reproduce.py`）。
- `/app/output`：**始终保持洁净**，默认仅落盘合同规定的最终成图（默认 `figure.png`）、`labels_check.json` 与 `result.json` 三文件；仅当 `output_contract` 显式要求 `report.md` 或 `reproduce.py` 时才复制进 `/app/output/`。支持在同一 `/app/output/` 目录上安全覆写重跑。

## 2. 嵌套 `output_contract` 解析与 `--finalize-values`

1. 原生兼容两种契约结构：
   - **嵌套对象契约**：如 `{"figure": {"type": "path", "required": true, "value": "figure.png"}, "labels_check": {"type": "path", "required": true, "value": "labels_check.json"}}`，自动将 `figure`、`labels_check` 等路径键映射到 `result.json` 顶层；
   - **列表契约**：兼容 `required_files` / `files` / `deliverables` 及 `allowed_files` 白名单。
2. `result.json` 顶层始终原样锁定 `case_id`，实时逐文件检查并写入 `all_present` 与 `deliverables.all_present`（严禁硬编码 `True`）。
3. **开放契约零回归**：若合同声明额外非路径必填字段（如数字、列表、对象、字符串），使用 `--finalize-values <contract_values.json>` 原子叠加至 `result.json` 顶层；凡未提供的必填字段一律触发 `missing_contract_fields` 硬失败，绝不静默跳过。

## 3. 软告警与硬失败分离

| 类别 | 触发条件 | `status` | 退出码 |
| --- | --- | --- | --- |
| 硬失败 | 缺候选图或不可读、宽高比偏差 `>5%`、`grid_corr < 0.88`、`color_cos < 0.95`、标签实读不符/漏译/删限定语、上下标压平、必交文件或必填契约字段缺失 | `"partial"` | `2` |
| 软告警 | `inspect` 只读探底提示、宽高比 `<=5%` 微漂移、2px 边墨提醒、缺可选库降级、无 VLM `--text-only`（`UNVERIFIABLE_BITMAP_OCR`） | `"completed"` | `0` |

## 4. 定向返修与故障恢复步骤

1. **审核未通过（`audit-only` 退出 2 或 `labels_check` 含失败项）**：运行 `repair-prompt --round 2` 生成仅聚焦失败项的定向提示词，在当前图上定点修补（最多 2–3 轮）。
2. **仅余单处擦除残影**：检查 `diff_heatmap.png` 与 `crops/*_3x.png` 定位像素框，构造 `patches.json` 执行 `patch` 微修，再复查 `audit-only`。
3. **宽图公式频发拼写失真**：切至路由 B（`grid` → `crop` → 局部原生修图 → `composite`），从根源消除缩放糊字。
4. **开放契约报 `missing_contract_fields`**：将计算好的自定义字段写入 `/app/work/contract_values.json`，带上 `--finalize-values` 重新执行 `audit` 覆写交付即可。
