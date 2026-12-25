---
name: pv-series-unify
description: 科研系列图素材复用与风格统一：只读探底摘要与起步配置、显式--spec/--plan优先覆盖、三通道SVG统一引擎、严格硬/软分级审计与开放契约交付。
---

# `pv-series-unify` · 系列图素材复用与风格统一

面向系列科研矢量图的三通道统一引擎（`inspect → draft → apply → verify`）：`inspect` 只读扫描 `/input` 与多路径 `resources.yaml` 产出 `series_digest.md` 与 `series.starter.json`（恒 `exit 0`）；显式 `--spec`/`--plan` 键永不被自动发现默认值覆盖；完整展开并剥离 `<style>`（`:root` 变量、`hsl()`、148 CSS 命名色），支持无标签 `<g>` 回溯绑定 `<defs><symbol>`、跨 `<tspan>` 单遍术语替换、拓扑新建、缺图回填与不可变继承。

## 一、四步工作流（64 轮 / 900 秒预算分配）

| 阶段 | 目标 | 预算 | 关键产物 |
| --- | --- | --- | --- |
| 1. `inspect` | 只读扫 `/input` 与 `resources.yaml`，分离图标与系列图、识别缺口（恒 `exit 0`） | 1–5 轮 / ≤60s | `/app/work/series_digest.md`, `series.starter.json`, `inspect.json` |
| 2. `draft` | 合并显式 `--spec`/`--plan` 或 `--inherit-from`，分配 Path A/B/C 与缺图需求单 | 6–15 轮 / ≤120s | `/app/work/plan.json`, `missing_figure_briefs.json` |
| 3. `apply` | 执行 Path A 原位统一、Path B 拓扑新建、Path C `generated_svg`/`generated_image` 回填 | 16–44 轮 / ≤480s | `/app/output/*.svg`（或 `figures/*.svg`） |
| 4. `verify` | 硬阻断 vs 软告警分级审计、`--finalize-values` 叠加与洁净交付（支持覆写重跑） | 45–58 轮 / ≤200s | `locked_*.json`, `report.md`, `result.json` |

## 二、标准命令块

```sh
PKG=/skills/weekly-skill
[ -d "$PKG/scripts" ] || PKG=.
python3 -B "$PKG/scripts/series_unify_cli.py" inspect --input-dir /input --work-dir /app/work
python3 -B "$PKG/scripts/series_unify_cli.py" draft --input-dir /input --work-dir /app/work --spec /app/work/series.starter.json
python3 -B "$PKG/scripts/series_unify_cli.py" apply --work-dir /app/work --output-dir /app/output --plan /app/work/plan.json
python3 -B "$PKG/scripts/series_unify_cli.py" verify --work-dir /app/work --output-dir /app/output --plan /app/work/plan.json
```

拓扑新建（Path B）、不可变继承、Path C 回填与开放契约顶层字段叠加示例：

```sh
PKG=/skills/weekly-skill
[ -d "$PKG/scripts" ] || PKG=.
python3 -B "$PKG/scripts/series_unify_cli.py" draft --input-dir /input --work-dir /app/work \
  --compose /app/work/compose.json --inherit-from /app/prev_output
python3 -B "$PKG/scripts/series_unify_cli.py" apply --work-dir /app/work --output-dir /app/output \
  --plan /app/work/plan.json --backfill /app/work/backfill.json
python3 -B "$PKG/scripts/series_unify_cli.py" verify --work-dir /app/work --output-dir /app/output \
  --plan /app/work/plan.json --finalize-values /app/work/contract_values.json
```

## 三、最小 JSON 配置骨架（显式 `--spec` 与 Path B `compose`）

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

Path C 回填文件 `/app/work/backfill.json` 格式示例（优先 `generated_svg` 经 Path A 审计，兜底 `generated_image`）：

```json
{
  "figures/fig3_stability.svg": {"generated_svg": "/app/work/gen_fig3.svg"},
  "figures/fig4_sem_inset.svg": {"generated_image": "/app/work/gen_fig4.png", "title": "SEM Cross-Section"}
}
```

## 四、硬阻断与软告警严格分离表

- **优先级锁**：`draft --spec` / `--plan` 中显式声明的 `style`、`assets_registry`、`terms` 或目标列表永远优先生效，绝不被自动发现默认值覆盖。
- **零误杀原则**：缺可选 PNG 渲染器、轻微字距提示（`soft_tight_text_spacing`）与多线宽提示（`soft_multi_stroke_width`）一律只入 `warnings[]`，恒返回 `exit 0` + `completed`。

| 故障现象 | 判定类型 | 恢复动作 |
| --- | --- | --- |
| `unfilled_required_figure` / `broken_use_ref` | 硬失败 (`exit 2`) | 按 `missing_figure_briefs.json` 回填或补齐 `<defs><symbol>` |
| `off_palette_color` / `asset_required_count_mismatch` / `lost_scientific_labels` | 硬失败 (`exit 2`) | 重跑 Path A 归一化或核对素材关键词绑定与术语表 |
| `inherited_style_tampered_sha256_mismatch` / `missing_contract_fields` | 硬失败 (`exit 2`) | 保持锁文件原样，或补充 `--finalize-values` 覆写交付 |
| `optional_png_renderer_unavailable` / `soft_tight_text_spacing` / `soft_multi_stroke_width` | 软告警 (`warnings[]`) | 自动记录并保持 `status: "completed"` 与 `exit 0` |

详细算法规范见 [methodology.md](notes/methodology.md)，输出契约与路径规则见 [contracts_recovery.md](notes/contracts_recovery.md)。
