---
name: pv-series-unify
description: 科研系列图素材复用与风格统一：三通道（Path A 原位统一 / Path B 拓扑新建 / Path C 缺图回填）与不可变样式继承 SVG 引擎。
---

# `pv-series-unify` · 系列图素材复用与风格统一

面向系列科研矢量图的三通道统一引擎（`inspect → draft → apply → verify`）：自动分离图标素材与系列主图，完整展开并剥离 `<style>`（支持 `:root` CSS 变量、`hsl()` 与 148 个 CSS 命名色），支持无标签 `<g>` 文本回溯绑定 `<defs><symbol>`、跨 `<tspan>` 最长优先单遍术语替换、拓扑新建矢量图、缺图回填与跨批次不可变继承。

## 一、四步工作流（64 轮 / 900 秒预算分配）

| 阶段 | 目标 | 预算 | 关键产物 |
| --- | --- | --- | --- |
| 1. `inspect` | 递归发现 `style.json`、`assets_map.json`、`terms.csv`、图标与系列 SVG、缺口图 | 1–6 轮 / ≤60s | `/app/work/inspect.json` |
| 2. `draft` | 分配 Path A/B/C，校验 `--inherit-from` 锁定哈希，生成缺图需求单 | 7–16 轮 / ≤120s | `/app/work/plan.json`, `missing_figure_briefs.json` |
| 3. `apply` | 执行 Path A 无损统一、Path B 拓扑新建、Path C `generated_svg`/`generated_image` 回填 | 17–44 轮 / ≤480s | `/app/output/*.svg`（或 `figures/*.svg`） |
| 4. `verify` | 审计断链 `<use>`、跑色、`required_counts` 与标签保真，洁净输出交付包 | 45–58 轮 / ≤200s | `locked_*.json`, `report.md`, `result.json` |

## 二、标准命令块

```sh
PKG=/skills/weekly-skill
[ -d "$PKG/scripts" ] || PKG=.
python3 -B "$PKG/scripts/series_unify_cli.py" inspect --input-dir /input --work-dir /app/work
python3 -B "$PKG/scripts/series_unify_cli.py" draft --input-dir /input --work-dir /app/work
python3 -B "$PKG/scripts/series_unify_cli.py" apply --work-dir /app/work --output-dir /app/output --plan /app/work/plan.json
python3 -B "$PKG/scripts/series_unify_cli.py" verify --work-dir /app/work --output-dir /app/output --plan /app/work/plan.json
```

拓扑新建（Path B）、不可变继承或 Path C 回填时，追加对应参数：

```sh
PKG=/skills/weekly-skill
[ -d "$PKG/scripts" ] || PKG=.
python3 -B "$PKG/scripts/series_unify_cli.py" draft --input-dir /input --work-dir /app/work \
  --compose /app/work/compose.json --inherit-from /app/prev_output
python3 -B "$PKG/scripts/series_unify_cli.py" apply --work-dir /app/work --output-dir /app/output \
  --plan /app/work/plan.json --backfill /app/work/backfill.json
```

## 三、最小 JSON 配置骨架（Path B `compose` 直接照抄）

```json
{
  "target_rel": "figures/fig2_pv_pipeline.svg",
  "title": "Perovskite Thin-Film Fabrication & Testing (PV-007)",
  "layout": "grid",
  "columns": 2,
  "nodes": [
    {"id": "spin", "label": "Spin Coating", "sublabel": "FAPbI3 Precursor", "asset": "film_layer"},
    {"id": "anneal", "label": "Thermal Annealing", "sublabel": "380 K / 15 min", "asset": "heater"},
    {"id": "jv", "label": "J-V Sweep", "sublabel": "AM 1.5G, Jsc (mA/cm²)", "asset": "solar_sim"},
    {"id": "pce", "label": "PCE Screening", "sublabel": "Voc (V) & FF (%)", "asset": "meter"}
  ],
  "edges": [
    {"source": "spin", "target": "anneal", "label": "107 °C"},
    {"source": "anneal", "target": "jv"},
    {"source": "jv", "target": "pce", "label": "PCE (%)"}
  ]
}
```

Path C 回填文件 `/app/work/backfill.json` 格式示例（优先 `generated_svg` 自动过 Path A 审计，兜底 `generated_image`）：

```json
{
  "figures/fig3_stability.svg": {"generated_svg": "/app/work/gen_fig3.svg"},
  "figures/fig4_sem_inset.svg": {"generated_image": "/app/work/gen_fig4.png", "title": "SEM Cross-Section"}
}
```

## 四、软告警与硬失败降级表

| 故障现象 | 判定类型 | 恢复动作 |
| --- | --- | --- |
| `unfilled_required_figure` / `broken_use_ref` | 硬失败 (`exit 2`) | 按 `missing_figure_briefs.json` 回填或补齐 `<defs><symbol>` |
| `off_palette_color` / `asset_required_count_mismatch` / `lost_scientific_labels` | 硬失败 (`exit 2`) | 重跑 Path A 归一化或核对素材关键词绑定与术语表 |
| `inherited_style_tampered_sha256_mismatch` | 硬失败 (`exit 2`) | 禁止篡改已锁定的 `locked_style.json` / `locked_assets.json` |
| `optional_png_renderer_unavailable` / `soft_tight_text_spacing` / `path_c_raster_embedded` | 软告警 (`warnings[]`) | 合同未强求 PNG 时自动放行，保持 `status: "completed"` |

详细算法规范见 [methodology.md](notes/methodology.md)，输出契约与路径规则见 [contracts_recovery.md](notes/contracts_recovery.md)。
