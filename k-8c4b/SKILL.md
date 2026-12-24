---
name: pv-label-refine
description: 科研图文字修正与中英双语排版：原生图像编辑提示词编译、SVG纯矢量精确改字、64x64结构色彩审计与3x局部放大实读核验。
---

# `pv-label-refine` · 科研图文字修正与中英双语排版

以**原生图像编辑**为主路径（SVG 输入走纯矢量 `<text>` 原位改字通道，严禁全图自动裁框回贴），覆盖错字修正、术语表全图/双语翻译、科学符号公式保真与长标题均衡两行换行+干净擦除旧标注四类场景。

## 一、三步工作流（64 轮 / 900 秒预算分配）

| 阶段 | 目标 | 预算 | 关键产物 |
| --- | --- | --- | --- |
| 1. `inspect` | 探测原图尺寸、调色板、`font_rules.json`、`terms.json` 与 `resources.yaml` | 1–4 轮 / ≤60s | `/app/work/inspect.json` |
| 2. `plan` (+ 编辑) | 硬锁目标语言、校验 100% 术语与限定语零删减，编译提示词或执行 `svg-edit` | 5–24 轮 / ≤360s | `/app/work/plan.json`, `edit_prompt.txt` |
| 3. `audit` | 64×64 非编辑区结构/色彩审计、导出 3× 局部对比图、独立实读核验并洁净交付 | 25–56 轮 / ≤420s | `/app/output/` 交付包与 `result.json` |

## 二、标准命令块

```sh
PKG=/skills/weekly-skill
[ -d "$PKG/scripts" ] || PKG=.
python3 -B "$PKG/scripts/label_refine_cli.py" inspect --input-dir /input --work-dir /app/work
python3 -B "$PKG/scripts/label_refine_cli.py" plan --input-dir /input --work-dir /app/work --spec /app/work/spec.json
```

若原图为纯矢量 `.svg`，直接执行无损原位改字：

```sh
PKG=/skills/weekly-skill
[ -d "$PKG/scripts" ] || PKG=.
python3 -B "$PKG/scripts/label_refine_cli.py" svg-edit --plan /app/work/plan.json --work-dir /app/work
```

完成原生修图（或 `svg-edit`）并独立实读 `/app/work/crops/*_3x.png` 后，运行审计与洁净交付：

```sh
PKG=/skills/weekly-skill
[ -d "$PKG/scripts" ] || PKG=.
python3 -B "$PKG/scripts/label_refine_cli.py" audit \
  --input-dir /input --work-dir /app/work --output-dir /app/output \
  --plan /app/work/plan.json --candidate /app/work/candidate.png --observations /app/work/observations.json
```

## 三、最小 JSON 配置骨架（直接照抄写入 `/app/work/spec.json`）

```json
{
  "source_language": "en",
  "target_language": "en",
  "instruction": "修正光伏器件 J-V 图中错字与单位，保留英文标签与实验限定语",
  "edits": [
    {"id": "title", "action": "edit", "scenario": "multiline_erase",
     "source_text": "Pervoskite Solar Cell J-V Curves at 380 K (n = 12)",
     "target_text": "Perovskite Solar Cell J-V Curves at 380 K (n = 12)",
     "max_lines": 2, "max_line_chars": 32, "bbox": [60, 12, 580, 62]},
    {"id": "yaxis", "action": "edit", "scenario": "symbol_fidelity",
     "source_text": "Jsc (mA/cm2)", "target_text": "Jsc (mA/cm²)",
     "bbox": [8, 120, 44, 340]},
    {"id": "device_id", "action": "keep",
     "source_text": "PV-007 (AM 1.5G)", "bbox": [420, 90, 560, 125]},
    {"id": "old_note", "action": "erase",
     "source_text": "DRAFT v1", "bbox": [460, 360, 580, 395]}
  ]
}
```

## 四、核心硬规则与故障降级表

- **语言硬锁定**：中文提问不改变英文原图语言；仅显式要求中译/双语时才切换 `zh`/`bilingual`，且 `terms.json` 必须 100% 翻译零遗漏。
- **科学符号与上下标**：安全折叠 `μ≡µ`、`℃≡°C`、`−≡-`；严守上下标 `CO₂ ≠ CO2`、`mA/cm² ≠ mA/cm2`。
- **软告警不降级**：分辨率/宽高比微漂移 `≤ 5%` 自动双线性缩放对比并记 `warnings[]`，严禁误判 `partial`。

| 故障现象 | 判定类型 | 恢复动作 |
| --- | --- | --- |
| `aspect_ratio_exceeded`（宽高比偏差 `> 5%`） | 硬失败 (`exit 2`) | 锁定原图尺寸重新原生编辑，切勿强行拉伸裁切 |
| `grid_corr < 0.88` 或 `color_cos < 0.95` | 硬失败 (`exit 2`) | 整图重画或风格偏移，缩小编辑提示词范围重跑 |
| `sub_superscript_mismatch` / `glossary_translation_incomplete` | 硬失败 (`exit 2`) | 补齐上下标或遗漏术语后重跑 `plan`/`audit` |
| `dimension_drift_within_5pct` / 缺 Pillow 回退纯标准库 PNG | 软告警 (`warnings[]`) | 自动完成比对与 3× 裁切，校验通过仍输出 `completed` |

详细算法规范见 [methodology.md](notes/methodology.md)，输出契约与目录规则见 [contracts_recovery.md](notes/contracts_recovery.md)。
