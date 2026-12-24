---
name: pv-template-adapt
description: 源绑定双模式学术PPT模板适配：Mode A起始稿无损/定向迁移(4:3↔16:9)与Mode B论文7类原生组件直迁、2D装饰避让、WCAG>=4.5、图片AR<=2%、有界4x1pt微调与独立review。
---

# `pv-template-adapt` · 学术 PPT 模板与格式适配

源绑定双模式原生适配 + 独立重渲染闭环（`prepare → build → review`）：同时支持 **Mode A**（已有起始稿迁移至目标机构模板，逐页显式 `preserve`/`revise` 并兼容 `4:3 ↔ 16:9` 等比换算）与 **Mode B**（论文/材料直接迁移至目标模板，300-DPI 真图裁剪 + 7 类原生 OOXML 学术组件）；全程锁定目标模板母版/版式/主题 `.xml` 与 `.rels` 双字节 SHA-256、零 `<a:normAutofit>`/`<a:spAutoFit>`、2D 非侵入式装饰避让、WCAG `>= 4.5:1` 逐格对比度自适应与有界 `4×1pt` 防溢出微调。

## 一、三阶段工作流（64 轮 / 900 秒预算分配）

| 阶段 | 目标 | 预算 | 关键产物 |
| --- | --- | --- | --- |
| 1. `prepare` | 画像目标模板（深浅底、WCAG 极性、装饰区坐标、母版 SHA-256）并按页索引源文 | 1–8 轮 / ≤80s | `/app/work/prepare.json` |
| 2. `build` | 执行 Mode A（`preserve`/`revise`）或 Mode B（7 类原生组件 + 源文数字/图号溯源） | 9–38 轮 / ≤460s | `/app/output/adapted.pptx`, `work/build_meta.json` |
| 3. `review` | 独立重读源文、重算母版/媒体哈希、核验 WCAG/AR 与实际导出 PDF 页数/可见文本 | 39–56 轮 / ≤260s | `review_report.json`, `page_diff.json`, `report.md`, `reproduce.py`, `result.json` |

## 二、标准命令块

```sh
PKG=/skills/weekly-skill
[ -d "$PKG/scripts" ] || PKG=.
python3 -B "$PKG/scripts/template_adapt_cli.py" prepare --input-dir /input --work-dir /app/work --template /input/target_template.pptx
python3 -B "$PKG/scripts/template_adapt_cli.py" build --input-dir /input --work-dir /app/work --output-dir /app/output --template /input/target_template.pptx --plan /app/work/plan.json
python3 -B "$PKG/scripts/template_adapt_cli.py" review --input-dir /input --work-dir /app/work --output-dir /app/output --template /input/target_template.pptx --plan /app/work/plan.json
```

## 三、最小 JSON 配置骨架（Mode B 写入 `/app/work/plan.json`）

```json
{
  "mode": "mode_b",
  "output_filename": "adapted.pptx",
  "ea_font": "Noto Sans CJK SC",
  "slides": [
    {"component": "cover", "title": "钙钛矿光伏薄膜退火工艺表征", "subtitle": "PV-007 系列模板适配报告", "authors": "PV Optics Lab"},
    {"component": "metric_banner", "title": "380 K 退火显著提升器件光电转换效率",
     "metrics": [{"value": "24.6%", "label": "PCE"}, {"value": "1.18 V", "label": "Voc"}, {"value": "25.4 mA/cm²", "label": "Jsc"}],
     "bullets": ["PV-007 较 300 K 对照（19.6%）提升 5.0%"],
     "evidence": [{"source": "paper.pdf", "page": 1, "quote": "PV-007 annealed at 380 K reached 24.6%, Voc 1.18 V, Jsc 25.4 mA/cm2, vs 19.6% at 300 K (gain 5.0%)"}],
     "bottom_bar": "数据来源：AM 1.5G 实验室封装批次"},
    {"component": "visual_panel", "title": "300-DPI 原图与暗底白托盘自适应",
     "pdf_crop": {"page": 2, "bbox_frac": [0.08, 0.10, 0.90, 0.42]},
     "bullets": ["Fig. 1 展示致密薄膜微观形貌"],
     "evidence": [{"source": "paper.pdf", "page": 2, "quote": "Fig. 1 shows dense perovskite film morphology"}]},
    {"component": "data_table", "title": "三温区光伏表征三线表对比",
     "table": {"headers": ["Condition", "Voc (V)", "PCE (%)"], "rows": [["300 K", "1.09", "19.6"], ["380 K", "1.18", "24.6"]], "baseline_row": 0, "highlight_row": 1},
     "evidence": [{"source": "paper.pdf", "page": 2, "quote": "Table 1 compares 300 K (1.09 V, 19.6%) and 380 K (1.18 V, 24.6%)"}]}
  ]
}
```

## 四、核心设计硬规则

- **Mode A 起始稿迁移保真**：
  - 逐页支持 `slide_mode: "preserve"`（无损保留原科学正文、备注与内嵌媒体/图表二进制 SHA-256）与 `"revise"`（定向更新并落盘 `page_diff.json`）。
  - 自动完成 `4:3 ↔ 16:9` 等比坐标换算，图片与图表保持真实纵横比不拉伸。
- **Mode B 论文直迁 7 类原生组件**：
  - `cover`（严禁出现内部 `case_id`）、`metric_banner`、`two_column`、`three_column`、`workflow_steps`。
  - `visual_panel`：支持 300-DPI 论文真图裁剪，宽图（`AR >= 1.6`）自动置顶，暗底模板上的白底图自动衬圆角白托盘。
  - `data_table`：原生学术三线表，显式支持 `baseline_row` 基线标注与 `highlight_row` 高亮行。
- **防三处复读与科学溯源守卫**：
  - 拦截标题、卡片正文与底栏提示三处机械复读（`triple_repeat_title_card_footer`）。
  - 核验每页正文及讲稿中的科学数字、物理单位与图/表编号均可在该页连续原文 `{source, page, quote}` 中溯源。
- **2D 装饰避让、WCAG、比例锁与有界 `4×1pt` 微调**：
  - 2D 矩形相交检测仅挪开实际碰撞装饰区的单个对象，绝不压扁整页正文区；母版/版式/主题 `.xml`+`.rels` 锁定 SHA-256。
  - 深浅背景卡片与透明表格单元格逐格计算 WCAG `>= 4.5:1` 对比度；裁切后图片比例误差 `<= 2%`；中文双写 `run.font.name` + `<a:ea>`。
  - 干净页绝不误缩（`steps = 0`）；溢出时执行有界 `4×1pt` 微调守住角色字号底线（绝不开 AutoFit），审核未通过即逐字节回退。

## 五、故障与降级对照表

| 故障现象 | 判定类型 | 恢复动作 |
| --- | --- | --- |
| `untraced_scientific_token` / `triple_repeat_title_card_footer` | 硬失败 (`exit 2`) | 补齐原文连续引文或消除标题/卡片/底栏三处复读 |
| `frozen_template_part_modified` / `mode_a_preserved_media_hash_lost` | 硬失败 (`exit 2`, 自动回退) | 已逐字节回退，检查目标模板母版与保留页媒体 |
| `wcag_contrast_below_4_5` / `image_aspect_ratio_exceeded_2pct` / `pdf_page_count_mismatch` | 硬失败 (`exit 2`, 自动回退) | 修正配色或裁切比例后重跑 `build` 与 `review` |
| `libreoffice_unavailable_keeping_editable_pptx` | 软告警 (`warnings[]`) | 保留可编辑 PPTX 与 OOXML 审计，绝不伪造 PDF |

详见 [methodology.md](notes/methodology.md) 与 [contracts_recovery.md](notes/contracts_recovery.md)。
