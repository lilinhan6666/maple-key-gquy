# 输出契约、沙盒隔离与故障恢复（`pv-label-refine`）

## 1. 三目录职责与洁净 `/app/output/` 规则

- `/input`：**绝对只读**，严禁写入或改名任何文件；`inspect` 同步扫描 `/app/environment/resources.yaml`、`/input/environment/resources.yaml`、`inbox/environment/resources.yaml`、`capability_scope.json`、`terms.json`/`terms.csv`、`font_rules.json` 与 `task.md`，自动感知 `vlm_ocr_detected` 与 `allow_text_only`。
- `/app/work`：存放全部中间与诊断产物（`inspect.json`、`inspect_digest.md`、`plan.starter.json`、`locked_prompt.txt`、`grid_0_1000.png`、`local_crops/`、`diff_heatmap.png`、`tiles_2x2/`、`crops/*_3x.png`、`repair_prompt_r*.txt`、`report.md`、`reproduce.py`）。
- `/app/output`：**始终保持洁净**，默认仅落盘合同规定的最终成图（默认 `figure.png`）、`labels_check.json` 与 `result.json` 三文件；仅当 `output_contract` 显式要求 `report.md` 或 `reproduce.py` 时才复制进 `/app/output/`。支持在同一 `/app/output/` 目录上安全覆写重跑。

## 2. 嵌套 `output_contract` 解析与 `--finalize-values`

1. 原生兼容两种契约结构：
   - **嵌套对象契约**：如 `{"figure": {"type": "path", "required": true, "value": "figure.png"}, "labels_check": {"type": "path", "required": true, "value": "labels_check.json"}}`，自动将 `figure`、`labels_check` 等路径键映射到 `result.json` 顶层；
   - **列表契约**：兼容 `required_files` / `files` / `deliverables` 及 `allowed_files` 白名单。
2. `result.json` 顶层始终原样锁定 `case_id`，实时逐文件检查并写入 `all_present` 与 `deliverables.all_present`（严禁硬编码 `True`）。
3. **开放契约零回归**：若合同声明额外非路径必填字段（如数字、列表、对象、字符串），使用 `--finalize-values <contract_values.json>` 原子叠加至 `result.json` 顶层；凡未提供的必填字段一律触发 `missing_contract_fields` 硬失败，绝不静默跳过。

## 3. 不自毁收口：硬阻断与诚实软告警分离

| 类别 | 触发条件 | `status` | 退出码 |
| --- | --- | --- | --- |
| 交付硬失败 | 缺候选图/空图/不可读、宽高比偏差 `>5%`（`aspect_ratio_exceeded`）、毁灭性整图重绘（`grid_corr < 0.65`）、必交文件或开放契约必填字段缺失、空编辑计划/删实验限定语 | `"partial"` | `2` |
| 诚实记录不自毁 | `glossary_translation_incomplete`、轻微结构漂移（`changed_ratio <= 0.08`）、单条 VLM 读回差异（`labels_check.json` 如实标 `verified: false` 与 `all_verified: false`）、宽高比 `<=5%` 微漂移、2px 边墨提醒、无 VLM 自动 `allow_text_only`（`UNVERIFIABLE_BITMAP_OCR`） | `"completed"`（如实写 `warnings[]` 与 `labels_check.json`） | `0` |

## 4. 定向返修与故障恢复步骤

1. **全图直出后 `audit-only` 未过或 VLM 实读有错**：运行 `repair-prompt --round 2` 生成仅聚焦失败项的定向提示词，在当前最佳候选图上定点修复（最多 2–3 轮）。
2. **仅余 1–2 处顽固局部字形/公式错拼**：再启用可选局部补刀（`grid` → `crop` → 局部原生修图 → `composite`），严禁首轮盲目裁切。
3. **仅余纯色底极小擦除残影**：用 `patch` 基于局部边缘底色定点消除，复跑 `audit-only` 验证。
4. **开放契约报 `missing_contract_fields`**：将计算好的自定义字段写入 `/app/work/contract_values.json`，带上 `--finalize-values` 重新执行 `audit` 覆写交付即可。
