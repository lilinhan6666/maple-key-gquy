---
name: pv-pub-figure
description: 科研数据出版级可视化：数据画像图型顾问（字典优先与替代图型拒绝理由）、9类出版图渲染（Okabe-Ito色盲友好、前提诊断显著性括号、SVG/PDF/300DPI PNG与2px裁切自检）及独立重开一致性核验。
---

# `pv-pub-figure` · 科研数据可视化

三阶段闭环（`advise → render → audit`）：先读取源表与数据字典完成列类型画像并输出推荐图型与拒绝替代图型的明确理由；再基于 Okabe-Ito 色盲友好调色板与双编码规则渲染 9 类出版级多子图，自动按正态性与方差齐性前提执行真实统计检验与显著性括号标注，同步导出可编辑 SVG + 矢量 PDF + ≥300 DPI PNG + 中英双语图注；最后由独立 `audit` 不重绘直接重开交付物核验每组 `N`/均值、分辨率、字体嵌入与 2px 边墨裁切。

## 一、三步工作流（64 轮 / 900 秒预算分配）

| 阶段 | 目标 | 预算 | 关键产物 |
| --- | --- | --- | --- |
| 1. `advise` | 画像 CSV/TSV/只读 SQLite 与数据字典（字典优先），给出推荐与拒绝理由 | 1–8 轮 / ≤80s | `/app/work/advice.json` |
| 2. `render` | 渲染单/双栏多子图（支持 `layout.json` 根坐标分支），导出 SVG/PDF/PNG/双语图注 | 9–40 轮 / ≤520s | `*.svg`, `*.pdf`, `*.png`, `captions.md`, `figure_manifest.json`, `reproduce.py`, `result.json` |
| 3. `audit` | 不重绘直接重开交付物反查源表 `N`/均值、DPI、SVG `<text>`、PDF 字体与 2px 裁切 | 41–56 轮 / ≤220s | `/app/work/audit_report.json` |

## 二、标准命令块

```sh
PKG=/skills/weekly-skill
[ -d "$PKG/scripts" ] || PKG=.
python3 -B "$PKG/scripts/pub_figure_cli.py" advise --input-dir /input --work-dir /app/work
python3 -B "$PKG/scripts/pub_figure_cli.py" render --input-dir /input --work-dir /app/work --output-dir /app/output --spec /app/work/fig_spec.json
python3 -B "$PKG/scripts/pub_figure_cli.py" audit --input-dir /input --work-dir /app/work --output-dir /app/output --spec /app/work/fig_spec.json
```

若 `/input/layout.json` 声明特殊根坐标布局，`render` 自动按归一化 `[x, y, w, h]` 坐标分支放置子图，亦可显式传入 `--layout /input/layout.json`：

```json
{
  "panels": [
    {"id": "A", "rect": [0.10, 0.16, 0.36, 0.72]},
    {"id": "B", "rect": [0.58, 0.16, 0.36, 0.72]}
  ]
}
```

## 三、最小 JSON 配置骨架（写入 `/app/work/fig_spec.json`）

```json
{
  "source": {"path": "pv_devices.csv"},
  "title": "Perovskite Thin-Film PCE & Stability Characterization",
  "filename_stem": "fig1_pv_summary",
  "journal_column": "double",
  "dpi": 300,
  "panels": [
    {"id": "p_box", "kind": "box", "group_col": "anneal_group", "value_col": "pce_pct",
     "title": "PCE by Annealing Temp", "ylabel": "PCE (%)", "significance": true, "error_bar": "SD"},
    {"id": "p_scatter", "kind": "scatter", "x": "voc_v", "y": "pce_pct",
     "title": "Voc vs PCE (OLS + 95% CI)", "xlabel": "Voc (V)", "ylabel": "PCE (%)"},
    {"id": "p_paired", "kind": "paired", "pre_col": "pce_pre", "post_col": "pce_post",
     "title": "Pre vs Post Annealing", "ylabel": "PCE (%)"},
    {"id": "p_line", "kind": "line", "x": "test_date", "y": "pce_pct", "series_col": "encap",
     "title": "Stability Over ISO Dates", "xlabel": "Date", "ylabel": "PCE (%)"}
  ]
}
```

## 四、出版级硬规则与图型清单

- **支持 9 类科研图型**：
  - `bar`（非负数据强制 `y = 0` 零基线，禁止截断柱轴）、`box`（叠加离散观测点）、`violin`（内嵌中位数与四分位）。
  - `histogram`、`scatter`（自动绘制 OLS 回归线与精确 95% 置信带）、`line`（原生解析 ISO 日期有序横轴 + 线型/点形双编码）。
  - `paired`（配对前后测轨迹连线）、`stacked_bar`（颜色 + 纹理双编码）、`heatmap`（感知均匀色图 + 数值标注）。
  - 类别数 `> 8` 时自动执行 `45°` 旋转防重叠；多子图左上角统一加粗标注大写字母 `A, B, C, ...`。
- **字典优先与替代图型拒绝**：
  - `data_dictionary.json`/`.csv` 中声明的 `continuous`/`nominal`/`ordinal`/`datetime`/`identifier` 永远覆盖自动推断。
  - `advice.json` 必须写出拒绝替代图型的明确理由（例如无序类别禁饼图与折线图、时间序列禁并列柱图、配对数据禁独立柱图）。
- **前提诊断与真实显著性标注**：
  - 启用 `significance: true` 且每组 `n >= 3` 且非零方差时，经 Shapiro-Wilk 正态检验与 Levene 方差齐性检验自动选择 Student/Welch t、Mann-Whitney、ANOVA+Tukey 或 Kruskal+Dunn（Holm），绘制规范括号（`*`/`**`/`***`/`ns`）。
  - 独立中英双语图注 `captions.md` 必含检验名、各组 `n`、误差棒定义（`SD`/`SEM`/`95% CI`）与 `p`/`alpha`。
  - 任一组 `n < 3` 或零方差仅画描述图并显式记 `test: not run`，绝不目测标星。
- **出版导出与无障碍硬标**：
  - 采用明暗交替排序的 Okabe-Ito 色盲友好调色板 + 线型/点形/纹理双编码 + 相邻色块感知灰度亮度差检查（`delta_L >= 0.16`）。
  - 适配期刊单栏（`3.3–3.5 in`）或双栏（`7.0 in`）；锁定 `pdf.fonttype = 42`、`svg.fonttype = 'none'`；同步导出 SVG + PDF + ≥300 DPI PNG + `reproduce.py`。
  - 全程零 Matplotlib 运行告警并通过 2px 外缘边墨裁切自检；`audit` 不重绘直接重开核验，任一子图失败即强制 `status: "partial"`。

## 五、故障与降级对照表

| 故障现象 | 判定类型 | 恢复动作 |
| --- | --- | --- |
| `panel_group_n_mismatch` / `panel_group_mean_mismatch` | 硬失败 (`exit 2`, 强制 `partial`) | 重跑 `render` 确保交付图与源表数据 100% 同源 |
| `border_2px_clipping_detected` / `reopen_png_border_clipping` | 硬失败 (`exit 2`, 强制 `partial`) | 增大画幅/边距或调整 `layout.json` 坐标消除边墨裁切 |
| `svg_not_editable_zero_text_nodes` / `png_resolution_below_300dpi` | 硬失败 (`exit 2`, 强制 `partial`) | 检查 `svg.fonttype='none'` 与 `dpi >= 300` 后重新导出 |
| `matplotlib_runtime_warnings` | 硬失败 (`exit 2`, 强制 `partial`) | 修复绘图参数或字体告警至零运行告警 |

设计规范与公式见 [methodology.md](notes/methodology.md)，契约与重开审计见 [contracts_recovery.md](notes/contracts_recovery.md)。
