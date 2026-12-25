# `pv-series-unify` 作品说明

## 一、好任务

光伏薄膜与光电材料表征论文及答辩中，一组系列图（如器件叠层结构图、薄膜制备与测试流程图、老化稳定性对照图）常由不同作者在不同工具中分批绘制：一方面存在内联 `<style>`、`:root` CSS 变量、`hsl()` 与 148 个命名色混用、字体字号与线宽圆角各自为政、同目录独立图标 SVG 混入待交付主图、文本跨 `<tspan>` 拆分导致术语替换错漏等工程痛点；另一方面，多轮增补新图时经常面临输入目录缺少某幅合同必交图，或后批次无意漂移前批次已锁定色板、又或者显式配置被自动发现默认值静默覆写的隐患。

## 二、好作品与已知边界

`pv-series-unify` 采用 `scripts/series_unify_cli.py`（薄 CLI）+ `lib/`（3 个核心模块）构成 `inspect → draft → apply → verify` 三通道加不可变继承的纯标准库 SVG 引擎：

1. **只读探底、显式配置优先与 CSS 展开（`lib/css_and_colors.py` + `lib/svg_engine.py`）**：`inspect` 恒返回 `exit 0`，递归扫描 `/input` 与多路径 `environment/resources.yaml`，准确分离独立图标素材与系列主图，自动生成 `/app/work/series_digest.md` 与 `/app/work/series.starter.json`；`draft --spec`/`--plan` 强制显式用户键最高优先级，绝不被自动发现默认值覆盖。Path A 完整解析 `:root` 变量（含 `var(--x, fallback)`）、`hsl()`、`rgb()` 与全部 148 个 CSS 命名色，展开并剥离 `<style>`，层级乘法计算有效透明度不重复相乘，统一字号、线宽、卡片圆角与缺失画布底色，`<marker>` 同步随连线配色，并通过最长优先跨 `<tspan>` 单遍术语替换与无标签 `<g>` 文本回溯精确绑定 `<defs><symbol>` 多色图标。
2. **Path B 拓扑新建、Path C 缺图回填与 SHA-256 不可变继承**：Path B 支持 `row`/`column`/`grid` 自动排布生成 100% 可编辑新矢量图；Path C 对照 `output_contract` 自动生成缺图需求单，支持 `generated_svg`（优先再过 Path A 审计）与 `generated_image`（data URI 嵌入并透明注明可编辑性受限）；`--inherit-from` 校验已锁定 `locked_style.json`/`locked_assets.json` 的 SHA-256 摘要，拦截任何静默篡改。
3. **硬阻断与软告警严格分离及开放契约交付（`lib/verify_and_report.py`）**：仅对真正硬错（缺必交图、断链 `<use>`、跑色、素材计数不符、丢科学标签、缺契约字段）返回 `partial` 与 `exit 2`；缺失可选 PNG 渲染器、轻微字距提示（`soft_tight_text_spacing`）与多线宽提示（`soft_multi_stroke_width`）一律只记入 `warnings[]` 且返回 `completed` + `exit 0`；支持同一 `/app/output/` 覆写重跑与 `--finalize-values` 原子叠加顶层自定义契约字段。

**已知边界**：（1）若输入目录缺少 `resvg_py` 与 `cairosvg` 且合同强制要求 `.png` 交付，脚本会诚实报 `required_png_render_failed` 而不伪造 PNG；（2）Path C 走栅格 `generated_image` 兜底回填时仅外层标题矢量可编辑，内嵌像素区已在报告与 `warnings[]` 中如实披露。

## 三、好效果

> **声明**：以上及下表全部为离线自建光伏合成样例与护栏对抗探针的实测结果，非官方隐藏案分。

在 Python 3.14 离线环境下依次运行 `python3 -B sandbox/try_offline.py`、`python3 -B sandbox/adversarial_probes.py`（离线合成护栏探针，非官方分数）与 `python3 -B -m unittest discover -s tests -v`，结果 **12/12 单元测试全通过（0 失败、0 跳过）**、**6/6 对抗探针全通过**，三通道沙盒演示（含 Path A/B/C 与跨批不可变继承）退出码 `0` 且包内 0 残留。

| 离线合成测试 / 对抗探针 | 对应机制 | 实测观测结果 | 判定 |
| --- | --- | --- | --- |
| `inspect` 扫 `resources.yaml` 与摘要/起步配置（探针 1） | `discover_input_assets` | 恒 `exit 0`，产出 `series_digest.md` 与 `series.starter.json` | 通过 |
| 显式 `--spec` 优先级不被自动默认值覆盖（探针 2） | `merge_explicit_spec_over_defaults` | `stroke_width=3.5` 与自定义术语 `OverridePCE` 完整生效 | 通过 |
| 跑色 + 断链 `<use>` + 丢科学标签故障注入（探针 3） | `audit_single_svg` | 同时捕获 3 类硬错并阻断 | 拦截 |
| 素材计数不符与未回填必交缺图注入（探针 4） | `verify_and_deliver_series` | 触发 `asset_required_count_mismatch` 与 `unfilled_required_figure` | 拦截 |
| 多线宽/紧字距/缺 PNG 渲染器软告警分级（探针 5） | `verify_and_deliver_series` | 全部记入 `warnings[]`，仍返回 `completed` 且 `all_present=true` | 通过 |
| 继承锁篡改拦截与 `--finalize-values` 覆写（探针 6） | `load_inherited_locks` + `verify` | 缺自定义字段与篡改锁均 `exit 2`；补齐字段后覆写通过 | 拦截/通过 |
| CSS 148 色 / 透明度 / 跨 `<tspan>` / 三通道全量单测 | `tests/` 12 项套件 | 覆盖 CSS 展开、无标签 `<g>` 回溯、Path A/B/C 与白名单隔离 | 12/12 通过 |
