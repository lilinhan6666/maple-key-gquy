# `pv-series-unify` 作品说明

## 一、好任务

在光伏薄膜与光电材料表征论文及答辩材料中，研究团队往往需要同时交付一整套结构图与工艺流程图（如钙钛矿器件叠层图、`380 K` 退火与 `J-V`/`EQE` 测试流水线、封装器件 `T80` 稳定性架构图）。这些图件常由不同作者用不同工具导出，普遍存在四类痛点：（1）图标素材 SVG 与待交付系列主图混杂在目录树中；（2）原 SVG 内嵌复杂 `<style>`（含 `:root` CSS 变量、`hsl()` 与 CSS 命名色）、未声明线宽、卡片圆角与字体层级混乱，或箭头 `<marker>` 与连线配色割裂；（3）无 `id`/`class` 的普通 `<g>` 难以批量绑定复用的多色 `<defs><symbol>` 图标，且术语替换易在跨 `<tspan>` 或长短词嵌套时出错；（4）部分合同必交图件尚未绘制，需要在同一套锁定色板下拓扑新建或结构化回填，同时支持后续批次不可变继承已有样式锁。

## 二、好作品与已知边界

`pv-series-unify` 采用 `scripts/`（薄 CLI）+ `lib/`（三模块高内聚引擎）架构，完整覆盖 `inspect → draft → apply → verify` 四步流水线与三通道能力：

1. **CSS 展平、148 命名色与跨 `<tspan>` 术语替换（`lib/css_and_colors.py`）**：内置完整 148 个标准 CSS 命名色表、`#hex`/`rgb()`/`hsl()` 解析器与 `:root` `var(--x, fallback)` 递归求值；按 `(id, class, tag)` 优先级展开标签、类、ID 及后代选择器与行内 `style=""`，彻底剥离 `<style>`；分层计算有效不透明度且不重复相乘覆写；将 `terms.csv` 按源词长度降序构造单遍正则，跨同级 `<tspan>` 一次性完成替换，避免 `"Perovskite Solar Cell"` 被短词误拆或二次替换。
2. **三通道 SVG 引擎与不可变继承（`lib/svg_engine.py`）**：递归发现兼容扁平/嵌套 `style.json`、多种形态 `assets_map.json` 与 `terms.csv`，严格分离独立图标 SVG 与系列主图。**Path A** 对已有 SVG 实施原位无损统一：嵌入保留多色细节的 `<defs><symbol>`、自动补全画布底色 `<rect>`、统一 `<text>`/`<tspan>` 层级字号与隐式 `stroke-width`、同步 `<marker>` 配色，并通过“组内 `<text>`（兼顾替换前后文本）回溯最近 `<g>`”为无标签组注入 `<use>`；**Path B** 支持 `row`/`column`/`grid` 拓扑一键构建 100% 可编辑矢量图；**Path C** 自动识别 `output_contract` 缺口并输出结构化 `missing_figure_briefs.json`，支持 `generated_svg`（再过 Path A 审计）与 `generated_image`（base64 封装并标注可编辑性限制）两种回填；`--inherit-from` 通过规范 JSON 的 SHA-256 摘要实现跨批次不可变锁继承。
3. **硬/软分离审计与动态路径交付（`lib/verify_and_report.py`）**：严格拦截未回填必交图、`<use>` 断链、跑色、`required_counts` 不匹配、科学标签丢失与 `<style>` 残留；缺失可选 PNG 渲染器（`resvg_py`/`cairosvg`）且合同未强求 PNG 时，以及轻度排版间距提醒和 Path C 栅格封装说明均记入 `warnings[]` 而不误降级 `partial`。输出自动兼容扁平与 `figures/` 嵌套合同路径，按 `allowed_files` 隔离辅助文件并实算 `all_present`。

**已知边界**：（1）CSS 解析覆盖常用选择器与变量，不支持 `:hover` 等动态伪类与 `@media` 媒体查询；（2）Path C 采用栅格图回填时受限于位图本质，无法恢复图内子元素矢量编辑性，报告与告警会显式声明。

## 三、好效果

> **声明**：以上及下表全部为离线自建光伏合成样例与故障注入的实测结果，非官方隐藏案分。

在本地 Python 3.14 离线环境下，对 `pv-series-unify` 执行 `--help`、零残留沙盒演示 `sandbox/try_offline.py` 与 `tests/` 全部 12 项单元及故障注入测试，结果 **12/12 全通过（0 失败、0 跳过）**；沙盒演示一次性跑通 Path A 原位统一 + Path B `grid` 拓扑新建 + Path C `generated_svg` 回填 + 二次批次 `--inherit-from` 不可变锁校验，退出码 `0` 且包内 0 文件残留。

| 离线合成测试 / 故障注入用例 | 对应模块与机制 | 实测观测结果 | 判定 |
| --- | --- | --- | --- |
| 148 CSS 命名色 + `hsl()` + `var()` 回退 | `parse_color_to_hex` | 148 色全覆盖，`rebeccapurple`/`hsl`/`var()` 精确转 `#RRGGBB` | 通过 |
| `<style>` 优先级展开与彻底剥离 | `expand_and_strip_style_blocks` | `#id > .class > tag` 生效，输出 SVG 中 `<style>` 数为 0 | 通过 |
| 层级不透明度计算防重复相乘 | `compute_effective_opacities` | 实算 `0.5 × 0.4 = 0.2`，未二次覆写父子节点 `opacity` | 通过 |
| 跨 `<tspan>` 最长优先单遍术语替换 | `replace_terms_single_pass_across_tspans` | `Perovskite Solar Cell` 先命中且无二次误替换 | 通过 |
| 图标 SVG 与系列主图自动分离 | `discover_input_assets` | `icons/solar.svg` 归入图标，`fig2_missing.svg` 识别为缺口 | 通过 |
| 无标签 `<g>` 回溯 + 多色 `<symbol>` + `<marker>` | `unify_svg_path_a` | 回溯注入 `<use>`、保留多色子节点、同步箭头颜色与背景框 | 通过 |
| Path B 三布局 + Path C 栅格回填 | `compose_svg_path_b` / `backfill` | `row`/`column`/`grid` 全生成；栅格回填标明 `raster_embedded_data_uri` | 通过 |
| 断链 `<use>` / 跑色 / 丢标签 / 计数不符注入 | `audit_single_svg` / `verify` | 全部硬错误被精准捕获并置 `status: "partial"` | 拦截 |
| 不可变继承锁篡改 / 未回填 Path C CLI 注入 | `series_unify_cli.py` | 篡改 `stroke_width` 触发 SHA-256 拒绝，CLI 退出码 `2` | 拦截 |
| 嵌套 `figures/` 路径 + 软告警 + `allowed_files` | `verify_and_deliver_series` | 含软告警仍输出 `completed`，白名单外 `report.md` 留 `work` | 通过 |
