---
name: pv-paper-deck
description: 证据先行论文转学术PPT：精确页数/时长读取、PDF按页索引与240-DPI同栏裁图、AST计算指标验真、负值安全柱图、三线表、4段互补讲稿与母版双字节SHA-256锁定。
---

# `pv-paper-deck` · 论文转学术 PPT

证据先行四阶段流水线（`ingest → profile → build → render-audit`）：按物理页建立可寻址原文/图注/表注索引，严格锁定精确页数与时长约束（绝不多出 1 页），验证每页连续原文证据与 AST 算术派生指标 `computed_metrics`，同步构建原生三线表、负值安全原生柱图、KPI 指标卡与 240-DPI 旋转页同栏裁图，并将 4 段互补讲稿写入 `<p:notesSlide>` 与 `speaker_notes.md`，全程保持母版/版式/主题双字节 SHA-256 不变与零 `<a:normAutofit>`/`<a:spAutoFit>`。

## 一、四阶段工作流（64 轮 / 900 秒预算分配）

| 阶段 | 目标 | 预算 | 关键产物 |
| --- | --- | --- | --- |
| 1. `ingest` | 按物理页索引 PDF/文本、图注/表注、源 SHA-256 及页数/时长约束 | 1–8 轮 / ≤80s | `/app/work/ingest.json` |
| 2. `profile` | 画像 `.pptx`/`.potx` 模板或 `starting_deck`（暗底、保护区、`fc-match`、锁定哈希） | 9–16 轮 / ≤80s | `/app/work/profile.json` |
| 3. `build` | 核验原文证据与 AST `computed_metrics`，构建原生组件与 4 段互补讲稿 | 17–42 轮 / ≤460s | `/app/output/presentation.pptx`, `work/evidence_audit.json` |
| 4. `render-audit` | 校核母版哈希/零 AutoFit/封面无 `case_id`，实投 LibreOffice+PyMuPDF，改坏逐字节回退 | 43–58 轮 / ≤220s | `speaker_notes.md`, `report.md`, `reproduce.py`, `result.json` |

## 二、标准命令块

```sh
PKG=/skills/weekly-skill
[ -d "$PKG/scripts" ] || PKG=.
python3 -B "$PKG/scripts/paper_deck_cli.py" ingest --input-dir /input --work-dir /app/work
python3 -B "$PKG/scripts/paper_deck_cli.py" profile --input-dir /input --work-dir /app/work
python3 -B "$PKG/scripts/paper_deck_cli.py" build --input-dir /input --work-dir /app/work --output-dir /app/output --plan /app/work/plan.json
python3 -B "$PKG/scripts/paper_deck_cli.py" render-audit --input-dir /input --work-dir /app/work --output-dir /app/output --plan /app/work/plan.json
```

## 三、最小 JSON 配置骨架（写入 `/app/work/plan.json`）

```json
{
  "title": "380 K 退火调控钙钛矿光伏薄膜效率研究",
  "output_filename": "presentation.pptx",
  "slides": [
    {"kind": "cover", "title": "380 K 退火提升钙钛矿薄膜 PCE 至 24.6%", "subtitle": "光伏薄膜表征组会报告", "authors": "PV Optics Group"},
    {"kind": "content", "title": "380 K 退火使平均 PCE 相对 300 K 对照提升 5.0 百分点",
     "bullets": ["PV-007 退火后 Voc=1.18 V、Jsc=25.4 mA/cm²", "[Schematic] 退火抑制晶界缺陷态"],
     "evidence": [{"source": "paper.pdf", "page": 1, "locator": "Abstract", "quote": "PCE reached 24.6% at 380 K", "kind": "measured", "confidence": "high", "supports": "PCE gain", "caveat": "n=12 lab batch"}],
     "computed_metrics": [{"name": "delta_pce", "value": 5.0, "formula": "pce_380 - pce_300", "inputs": {"pce_380": 24.6, "pce_300": 19.6}}],
     "chart": {"categories": ["300K", "350K", "380K", "Aged-Delta"], "series": [{"name": "PCE / Delta (%)", "values": [19.6, 22.0, 24.6, -1.4]}]},
     "speaker_notes": {
       "opening": "这一页直接对比不同退火温区对器件转换效率的定量提升。",
       "interpretation": "对比可见 380 K 器件达到 24.6%，老化衰减仅负 1.4 个百分点。",
       "caveat_transition": "该结论基于 12 枚实验室小面积器件，下一页展示三线表参数。",
       "qa_prep": "如被问及湿度稳定性，可引用 1000 h 封装追踪数据。"
     }}
  ]
}
```

## 四、硬规则清单（0 例外）

- **精确页数与时长读取**：
  - 同时检查 `case` 顶层、`case["output_contract"]` 与 `case["constraints"]` 中的整数页数（`slide_count`/`page_count`/`max_slides`/`num_slides`）与汇报时长（`seconds`/`duration_seconds`/`duration_minutes`）。
  - 严格按目标页数生成，绝不擅自追加封面或致谢多出 1 页。
- **证据溯源与 AST 算术验真**：
  - 每页正文配单结论 Action Title + 3–5 精炼要点 + 连续原文 `{source, page, locator, quote, kind, confidence, supports, caveat}`。
  - 所有算术推导值必须声明在 `computed_metrics`（`{"name", "value", "formula", "inputs"}`）并经 AST 安全求值验真，杜绝幻觉差值。
  - 严格区分 `[Schematic]` 示意图与实测数据；前人基线（`kind: "prior_baseline"`）必须显式写明 `attribution` 归属。
- **母版双字节锁定与零 AutoFit**：
  - `ppt/slideMasters/`、`ppt/slideLayouts/`、`ppt/theme/` 下全部 `.xml` 与 `_rels/*.rels` 锁定双字节 SHA-256。
  - 全稿幻灯片严禁 `<a:normAutofit>`/`<a:spAutoFit>`（原模板冻结区自带则保留原字节并记软告警）。
  - 含中文/东亚字符时同步写 `run.font.name` 与 `<a:ea typeface="..."/>`；删除未用空占位符并保留 `<a:fld>` 动态页码；封面严禁出现内部 `case_id`。
- **原生视觉组件与 240-DPI 同栏裁图**：
  - 支持 240-DPI 旋转页 PDF 同栏题注裁图（`pdf_figure_crop: {"page": 2, "caption_query": "Fig. 1"}`）。
  - 支持原生学术三线表（`table: {"headers": [...], "rows": [...]}`）与 KPI 指标卡（`kpi_cards`）。
  - 负值安全原生柱图（`chart`）强制写入 `<c:invertIfNegative val="0"/>` 与 `<c:crosses val="autoZero"/>`。
  - 支持 `.pptx`/`.potx` 模板画像（暗底检测、装饰保护区、`fc-match` 缺字检查）。
  - 存在 `starting_deck` 时自动进入改编模式，留存逐页改动清单 `slide_changes.json` 并保持母版锁定。
- **4 段互补讲稿防复读**：
  - 按 `opening` / `interpretation` / `caveat_transition` / `qa_prep` 同步写入 `<p:notesSlide>` 与 `speaker_notes.md`。
  - 自动计算正文与讲稿词重叠度，机械复读触发 `notes_body_high_duplication` 软告警。
  - 若 `render-audit` 检出空白页或母版锁违例，自动逐字节回退至 `prev_backup.pptx` 并返回 `partial`。

## 五、故障与降级对照表

| 故障现象 | 判定类型 | 恢复动作 |
| --- | --- | --- |
| `pdf_encrypted_unreadable` / `pdf_no_text_layer_scanned` | 硬失败 (`exit 2`) | 诚实降级并提示提供可提取文本层 PDF 或 Markdown 稿 |
| `ungrounded_evidence_quote` / `computed_metric_mismatch` | 硬失败 (`exit 2`) | 核对原文逐字引文与 AST 算式后重跑 `build` |
| `slide_count_contract_mismatch` / `cover_contains_internal_case_id` | 硬失败 (`exit 2`) | 精确对齐合同页数并清除封面 `case_id` |
| `frozen_template_part_modified` / `rendered_blank_pages` | 硬失败 (`exit 2`, 自动回退) | 已逐字节回退至前一版备份，排查后再建 |
| `libreoffice_unavailable` / `notes_body_high_duplication` | 软告警 (`warnings[]`) | 保留可编辑 PPTX 与结构校验，绝不伪造 PDF，保持 `completed` |

详见 [methodology.md](notes/methodology.md) 与 [contracts_recovery.md](notes/contracts_recovery.md)。
