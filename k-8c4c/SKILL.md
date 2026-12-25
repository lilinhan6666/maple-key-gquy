---
name: pv-label-refine
description: 科研图文字修正与中英双语排版：双路由原生修图（全图原生编辑 / 0-1000坐标裁切羽化回贴）、SVG纯矢量精准改字、无副作用审计与定向返修闭环、局部Pillow微修补刀及洁净3文件契约交付。
---

# `pv-label-refine` · 科研图文字修正与中英双语排版

面向光伏薄膜与光电材料表征图的双路由文字修正与中英双语排版工作流：优先采用**原生图像编辑**保持原图排版风格与曲线细节（矢量 `.svg` 直走 `<text>` 原位改字），面向 1–5 处局部错字或横版宽图（`W/H >= 1.8`）细密公式提供**高分局部裁切 + 羽化回贴**路由，并通过无副作用审计、平台视觉独立读回、最多 2–3 轮定向返修与终图单点微修实现高保真收口。

## 一、双路由选择与 64 轮 / 900 秒预算节奏

| 场景特征 | 推荐路由 | 核心优势 |
| --- | --- | --- |
| 原图为 `.svg` | 矢量直通：`plan → svg-edit → audit` | `<text>`/`<tspan>` 原位改字，零栅格重采样 |
| 全图术语翻译 / 中英双语 / 超过 5 处散落标签 | **路由 A（全图原生编辑）**：`inspect → plan → 原生修图 → audit-only → 读回/返修 → audit` | 一次性统一全图排版与字体视觉 |
| 1–5 处局部错字、单处水印擦除或宽幅横图（`W/H >= 1.8`）细小公式 | **路由 B（局部高分裁切回贴）**：`inspect → grid → crop → 局部原生修图 → composite → audit-only → 读回 → audit` | 避免宽图压缩失真，非编辑区像素 100% 锁定 |

| 阶段 | 建议轮次 / 耗时 | 关键动作与产出 |
| --- | --- | --- |
| 1. `inspect` 只读探底 | 1–4 轮 / ≤60s | 扫描原图、`resources.yaml`、`terms.json`/`terms.csv`、`font_rules.json`、`task.md` → 写出 `/app/work/inspect_digest.md`、`plan.starter.json`、`locked_prompt.txt`（恒 `exit 0`） |
| 2. `plan` (+ `grid`/`crop`) | 5–16 轮 / ≤180s | 零像素框即可编译四场景锁定提示词；宽图或局部修改按需导出 `grid_0_1000.png` 与高分局部裁切 |
| 3. 原生修图 + `audit-only` + 视觉读回 | 17–44 轮 / ≤420s | 调用平台原生图像编辑工具生图 → `audit-only` 产出热图/`2×2`切片/`3×`对照条 → 调平台视觉工具逐项实读；失败项走 `repair-prompt`（2–3 轮）或 `patch` 单点微修 |
| 4. `audit` 单步收口 | 45–60 轮 / ≤200s | `--native-edit <成图> --observations <读回.json>`（无 VLM 时 `--text-only`）一次完成审计、嵌套契约映射与洁净 `/app/output/` 交付 |

## 二、标准命令块与平台工具闭环

### 1. 只读探底（零像素框直接产出摘要、起步配置与锁定提示词）

```sh
PKG=/skills/weekly-skill
[ -d "$PKG/scripts" ] || PKG=.
python3 -B "$PKG/scripts/label_refine_cli.py" inspect --input-dir /input --work-dir /app/work
```

阅读 `/app/work/inspect_digest.md` 与 `/app/work/plan.starter.json`，结合 `/input/task.md`（及 `/input/terms.json`）补全精准编辑项后编译正式计划：

```sh
PKG=/skills/weekly-skill
[ -d "$PKG/scripts" ] || PKG=.
python3 -B "$PKG/scripts/label_refine_cli.py" plan \
  --input-dir /input --work-dir /app/work --spec /app/work/spec.json
```

### 2. 调用平台原生修图工具（路由 A 全图 vs 路由 B 局部高分回贴）

1. **探测环境工具**：先查 `inspect_digest.md` 中解析出的 `resources.yaml`（依次探测 `/app/environment/resources.yaml`、`/input/environment/resources.yaml`、`inbox/environment/resources.yaml`）以及当前会话已挂载的图像编辑工具与视觉读图工具。
2. **路由 A（全图原生编辑）**：将 `/input/original.png` 与 `/app/work/locked_prompt.txt` 完整原文提交给平台原生图像编辑工具，锁定原图纵横比与分辨率，结果存为 `/app/work/candidate_r1.png`。
3. **路由 B（宽图 `W/H >= 1.8` 或 1–5 处局部修改）**：先叠加 `0–1000` 坐标网格由视觉工具读取待改框，再导高分局部裁切送平台原生修图，最后羽化回贴至原图：

```sh
PKG=/skills/weekly-skill
[ -d "$PKG/scripts" ] || PKG=.
python3 -B "$PKG/scripts/label_refine_cli.py" grid --image /input/original.png --work-dir /app/work
python3 -B "$PKG/scripts/label_refine_cli.py" crop --image /input/original.png --id formula_1 \
  --bbox 120,760,460,910 --bbox-unit grid_1000 --work-dir /app/work
# 将 /app/work/local_crops/formula_1_crop.png 送平台原生修图，保存为 formula_1_edited.png 后回贴：
python3 -B "$PKG/scripts/label_refine_cli.py" composite --base /input/original.png \
  --edited-crop /app/work/local_crops/formula_1_edited.png \
  --meta /app/work/local_crops/formula_1_crop.meta.json --out /app/work/candidate_r1.png
```

4. **SVG 矢量通道**（当原图为 `.svg` 时直接无损改字，跳过栅格修图）：

```sh
PKG=/skills/weekly-skill
[ -d "$PKG/scripts" ] || PKG=.
python3 -B "$PKG/scripts/label_refine_cli.py" svg-edit --plan /app/work/plan.json --work-dir /app/work
```

### 3. 无副作用审计、VLM 独立实读与 2–3 轮定向返修闭环

先执行 `audit-only`（只写 `/app/work/`，**绝不污染 `/app/output/` 或写出 `partial`**），自动输出 `diff_heatmap.png`、`tiles_2x2/`、`crops/*_3x.png`（`BEFORE | AFTER | DIFF` 三联放大条）与 `2px` 边缘裁切检测：

```sh
PKG=/skills/weekly-skill
[ -d "$PKG/scripts" ] || PKG=.
python3 -B "$PKG/scripts/label_refine_cli.py" audit-only \
  --plan /app/work/plan.json --candidate /app/work/candidate_r1.png --work-dir /app/work
```

随后按以下 4 步完成视觉核验与定向收敛：
1. **独立视觉实读**：调用平台 VLM/图像查看工具逐张读取 `/app/work/crops/*_3x.png`、`tiles_2x2/` 与 `diff_heatmap.png`，严格按图像像素实际呈现逐字抄录至 `/app/work/observations.json`（严禁照抄 `spec.json` 中的 `target_text`），核查上下标（`CO₂`/`mA/cm²`/`cm⁻³`）、正负号、实验限定语及擦除区域是否残留浅色笔画。
2. **第 2–3 轮定向返修**：若 `audit-only` 退出 `2` 或实读发现错拼/漏译/压平上下标，将未通过项写入 `/app/work/labels_check_r1.json`，编译仅覆盖失败项的定向修复 Prompt，在**当前最佳候选图**上继续原生局部修复（避免推倒重来造成其他已过标签回退）：
   ```sh
   PKG=/skills/weekly-skill
   [ -d "$PKG/scripts" ] || PKG=.
   python3 -B "$PKG/scripts/label_refine_cli.py" repair-prompt \
     --plan /app/work/plan.json --labels-check /app/work/labels_check_r1.json \
     --audit-report /app/work/audit_only_report.json --round 2 --work-dir /app/work
   ```
3. **终图单点微修补刀**：若所有文字均已通过，仅剩纯色背景上的极小擦除残影或单处数字微调，使用 `patch` 基于局部外框 2px 中位底色做精准手术（不覆盖既有合格修改）：
   ```sh
   PKG=/skills/weekly-skill
   [ -d "$PKG/scripts" ] || PKG=.
   python3 -B "$PKG/scripts/label_refine_cli.py" patch \
     --candidate /app/work/candidate_r2.png --patches /app/work/patches.json --out /app/work/candidate_final.png
   ```
4. **复验确认**：每次返修或 `patch` 后重跑一次 `audit-only` 并复读改动切片，更新 `observations.json`。

#### VLM 独立实读核对要点（严禁照抄预期文本）

- **拼写与大小写**：逐字母核对专有名词（`Perovskite`、`Voc`、`Jsc`、`PCE`、`AM 1.5G`）及连字符。
- **科学符号与上下标**：肉眼辨认 `CO₂`、`mA/cm²`、`cm⁻³`、`μm`、`±`、`≤` 是否保持真实上下标而非压平 ASCII。
- **限定语与样本量**：确认 `n = 12`、`380 K`、`± 0.4%`、`100 mW/cm²` 等实验条件未被修图模型吞掉或篡改。
- **擦除区与边墨检查**：放大核查擦除框内无浅灰重影，且 `diff_heatmap.png` 仅在目标编辑框内发亮、四周边框无文字贴边裁切。
- **多轮收口纪律**：定向返修在最佳中间图上最多执行 2–3 轮；如仅剩纯色底微瑕则切 `patch` 补刀，禁止反复整图重绘引入新回归。

### 4. 单步最终交付（洁净 `/app/output/`）

```sh
PKG=/skills/weekly-skill
[ -d "$PKG/scripts" ] || PKG=.
python3 -B "$PKG/scripts/label_refine_cli.py" audit \
  --input-dir /input --work-dir /app/work --output-dir /app/output \
  --plan /app/work/plan.json --native-edit /app/work/candidate_final.png \
  --observations /app/work/observations.json
```

若运行环境确实无 VLM/OCR 读图工具，完成像素/结构/契约校验后加 `--text-only`（写入 `visual_verified: false` 与 `UNVERIFIABLE_BITMAP_OCR`，仍以 `completed` + `exit 0` 诚实交付）；若开放契约含额外顶层自定义字段，追加 `--finalize-values /app/work/contract_values.json` 原子叠加。

## 三、最小 JSON 配置骨架（直接照抄）

### `/app/work/spec.json`（零框启动或带 `grid_1000` 坐标）

```json
{
  "source_language": "en",
  "target_language": "en",
  "instruction": "Fix typo and unit symbols on PV J-V plot without translating English labels",
  "edits": [
    {"id": "title", "action": "edit", "scenario": "multiline_erase",
     "region": "top_title",
     "source_text": "Pervoskite Solar Cell J-V Curves at 380 K (n = 12)",
     "target_text": "Perovskite Solar Cell J-V Curves at 380 K (n = 12)",
     "max_lines": 2, "max_line_chars": 34},
    {"id": "yaxis", "action": "edit", "scenario": "symbol_fidelity",
     "region": "left_y_axis",
     "source_text": "Jsc (mA/cm2)", "target_text": "Jsc (mA/cm²)",
     "bbox": [18, 280, 90, 740], "bbox_unit": "grid_1000"},
    {"id": "device_id", "action": "keep",
     "source_text": "PV-007 (AM 1.5G)"},
    {"id": "old_note", "action": "erase",
     "source_text": "DRAFT v1", "bbox": [720, 840, 940, 930], "bbox_unit": "grid_1000"}
  ]
}
```

### `/app/work/observations.json` 与 `/app/work/patches.json`

```json
{"observations": [
  {"id": "title", "observed_text": "Perovskite Solar Cell J-V Curves\nat 380 K (n = 12)", "erased": false},
  {"id": "yaxis", "observed_text": "Jsc (mA/cm²)", "erased": false},
  {"id": "device_id", "observed_text": "PV-007 (AM 1.5G)", "erased": false},
  {"id": "old_note", "observed_text": "", "erased": true}
]}
```

```json
{"patches": [
  {"op": "erase_spot", "bbox": [720, 840, 940, 930], "bbox_unit": "grid_1000"}
]}
```

## 四、四场景编译规则与故障降级表

- **英文定点纠错锁语言**：当 `target_language == "en"` 时自动编译纯英文 Prompt，中文任务描述（含“不要翻译成中文”等否定句）绝不会触发英文图汉化。
- **术语全量翻译与防误报**：要求中译/双语时，`terms.json` 以编号清单 100% 强制映射；EN→ZH 模式仅核验数值与物理单位保留，绝不对中文译文误报 `qualifier_dropped`。
- **宽幅公式与长标题**：`W/H >= 1.8` 自动附带逐字符拼写引导（`CO₂`、`mA/cm²`、`μm`）；长标题自动均衡两行不拆原子单位，擦除项强制 `0` 残影。
- **洁净 `/app/output/` 契约**：原生解析嵌套 `output_contract`（如 `{"figure":{"type":"path","value":"figure.png"}, "labels_check":...}`），默认仅落盘 `figure.png`、`labels_check.json`、`result.json` 三文件，中间切片/热图/报告/复现脚本统一留存 `/app/work/`。

| 故障现象 | 判定类型 | 恢复动作 |
| --- | --- | --- |
| `aspect_ratio_exceeded`（宽高比偏差 `> 5%`） | 硬失败 (`exit 2`) | 锁定原图画幅重新修图，或改走 `crop` + `composite` 路由 |
| `grid_corr < 0.88` 或 `color_cos < 0.95` | 硬失败 (`exit 2`) | 原生编辑改动了曲线/底色；缩小提示词范围或切换局部 `crop` 回贴 |
| `sub_superscript_mismatch` / `glossary_translation_incomplete` | 硬失败 (`exit 2`) | 用 `repair-prompt` 定向修复上下标或补齐遗漏术语，最多 2–3 轮 |
| `missing_contract_fields`（开放契约缺顶层自定义字段） | 硬失败 (`exit 2`) | 填入 `/app/work/contract_values.json` 后带 `--finalize-values` 覆写交付 |
| `dimension_drift_within_5pct` / `border_2px_ink_clipping` / `UNVERIFIABLE_BITMAP_OCR` | 软告警 (`warnings[]`) | 自动记录并完成洁净交付，硬校验通过时恒返回 `completed` 与 `exit 0` |

详见算法说明 [methodology.md](notes/methodology.md) 与契约故障手册 [contracts_recovery.md](notes/contracts_recovery.md)。
