# 方法与边界规范（`pv-series-unify`）

## 1. 递归发现与图标/系列主图分离

- 自动递归扫描 `/input`，兼容扁平与嵌套 `style.json`（`palette`/`colors`/`typography`/`geometry`）、多种形态 `assets_map.json`（扁平映射、对象列表、含 `required_counts` 字典）以及 `terms.csv`（支持 `from,to` / `source,target` / `old,new` / `en,zh` 等常见表头）。
- 严格区分位于 `assets/`、`icons/`、`symbols/` 目录或被 `assets_map.json` 引用的独立图标 SVG 与合同待交付系列主图，绝不把独立图标误当成需要输出的主图，也不把主图误注册为图标。

## 2. Path A 原位无损统一机制

1. **CSS `<style>` 解析、展开与彻底剥离**：提取 `:root` 自定义属性并递归求值 `var(--token, fallback)`；将 `#rgb`/`#rrggbb`/`rgb()`/`hsl()` 与全部 148 个标准 CSS 命名色转为标准 `#RRGGBB`；按 `(id, class, tag)` 优先级展开标签、类、ID 与后代选择器及行内 `style="..."` 到呈现属性，随后彻底删除所有 `<style>` 节点。
2. **层级不透明度不重复相乘**：沿祖先链计算有效不透明度 `effective_opacity = parent_eff * own_opacity` 供分析记录，而不将父级 `<g opacity="...">` 错误覆写进子节点的同时又保留父级属性。
3. **字体、线宽、圆角与画布底色统一**：为无标签 `<text>` 及嵌套 `<tspan>` 按视觉层级（`title`/`section`/`label`/`caption`）量化字号并统一 `font-family`；显式补全隐式 `stroke-width`；统一卡片 `<rect>` 圆角 `rx`/`ry`；缺失画布底色时自动在 `<defs>` 后注入全画布 `<rect data-role="canvas-bg">`。
4. **多色 `<defs><symbol>`、`<marker>` 同步与文本回溯绑定**：嵌入图标 `<symbol>` 时保留内部多色细节；连线配色变化时自动生成并绑定同色 `<marker id="arrow_<HEX>">`；面对无 `id`/`class` 的普通 `<g>` 组，依据子节点 `<text>` 匹配素材关键词并向上回溯最近 `<g>` 注入 `<use href="#sym_...">`，实现 `required_counts` 精准校验。
5. **最长优先跨 `<tspan>` 单遍术语替换**：将术语按源词长度降序构造单遍正则，拼接 `<text>` 及其子 `<tspan>` 文本后一次扫描完成替换，避免短词误拆长词与二次覆盖。

## 3. Path B、Path C 与不可变继承

- **Path B (`compose`)**：基于锁定色板、已注册 `<symbol>` 与 `nodes`/`edges`/`layout`（`row`/`column`/`grid`）直接生成 100% 可编辑矢量 SVG。
- **Path C（缺图探测与回填）**：比对 `output_contract` 发现输入缺失的必交图后输出 `missing_figure_briefs.json`；回填 `generated_svg` 自动再走 Path A 统一与审计，回填 `generated_image` 则以 `data:image/png;base64,...` 封装并显式标注 `editability_limitation: "raster_embedded_data_uri"` 软告警。
- **不可变继承 (`--inherit-from`)**：通过规范 JSON 的 SHA-256 摘要锁定 `locked_style.json` 与 `locked_assets.json`，任何静默篡改均在 `draft` 阶段即被拦截。

## 4. 已知边界

- CSS 选择器支持常见标签、类、ID、复合及后代选择器，不支持伪类（`:hover`）与 `@media` 动态规则。
- Path C 使用栅格图回填时仅能作为位图嵌层封装，无法恢复内部子图元矢量编辑性，报告中会如实声明。
