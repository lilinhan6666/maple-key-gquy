# `pv-label-refine` 作品说明

## 一、好任务

科研投稿与答辩返修中，光伏薄膜与光电表征图（如钙钛矿器件 `J-V` 曲线、`EQE` 光谱、退火温区 `PCE (%)` 演变图）频繁面临“只改图内文字、绝不破坏原图数据曲线与配色”的精细排版需求：既包括局部拼写修正（如 `Pervoskite` → `Perovskite`）、中文报告所需的术语表 100% 翻译与中英双语标注，也涉及科学符号上下标保真（`mA/cm²`、`CO₂`、`μm`、`±`、`≤`）以及长标题均衡两行换行叠加旧草稿水印擦除。

该任务的核心难点在于三对工程张力：第一，中文提问下模型极易误将英文科研图擅自汉化，或在中译时遗漏术语表条目与 `n = 12`、`380 K`、`AM 1.5G` 等实验限定语；第二，若采用“机械裁框抹白再贴默认字体”会严重破坏科研排版风格，而采用原生图像编辑又常产生 1–2 px 抗锯齿抖动或轻微尺寸缩放，过严的像素全等校验会误杀合格成图；第三，单纯信任模型自述文字极易漏检 `CO₂` 被压平为 `CO2` 或擦除残影。因此，把该流程固化为低摩擦、可审计、硬/软分层清晰的 Skill 包具有明确工程价值。

## 二、好作品与已知边界

`pv-label-refine` 采用 `scripts/`（薄 CLI）+ `lib/`（高内聚模块）分层架构，围绕 `inspect → plan → (svg-edit / 原生修图) → audit` 形成完整闭环：

1. **输入探测与四场景提示词编译（`lib/probe_and_plan.py`）**：自动识别 `/input/original.png`（或 `.svg`/`.jpg`）几何尺寸与主调色板，兼容 `terms.json`/`glossary.json`/`terms.csv` 与 `environment/resources.yaml`。语言锁定器默认锁定原图语种，仅在显式请求中译/双语时切换 `zh`/`bilingual` 并强制 100% 覆盖术语表；内置限定语提取器阻止删减 `±`、`n =`、`AM 1.5G`、`K/°C` 等条件；均衡两行换行算法将 `100 mW/cm²`、`± 0.4%` 作为原子单位防止错位折行。
2. **防误杀 64×64 结构审计与矢量直通通道（`lib/image_audit.py`）**：栅格路径优先使用 Pillow 读取 `RGBA`/`LA`/索引 `P`/灰度 `L`/JPEG 并统一合成至纯白 RGB 画布（缺失 Pillow 时平滑回退纯标准库 PNG 编解码器）；候选图宽高比偏差 `<= 5%` 时自动双线性缩放到原图尺寸并记入 `warnings[]`，避免分辨率微差导致崩溃；审计时将编辑框外扩 `20px` 后下采样至 `64×64`，以非编辑区灰度皮尔逊相关 `grid_corr >= 0.88` 和全局 RGB 余弦 `color_cos >= 0.95` 拦截整图重画与风格偏移，同时导出 `3×` 局部前后对比裁切图至 `/app/work/crops/` 供独立实读；面对 `.svg` 输入则直接走纯矢量 `<text>`/`<tspan>` 原位编辑通道，零栅格失真。
3. **科学符号严谨核验与洁净契约交付（`lib/contract_io.py`）**：文字实读核验仅安全折叠 visually equivalent 字符（`μ≡µ`、`℃≡°C`、`−≡-`），严格拦截上下标被压平（`CO₂ ≠ CO2`、`cm⁻³ ≠ cm-3`）；动态解析 `/input/case.json["output_contract"]`，原样保留 `case_id`，逐文件实算 `all_present`，按 `allowed_files` 隔离草稿与交付物，在硬校验全过时输出 `status: "completed"` 而绝不因软告警误降级为 `partial`。

**已知边界**：（1）栅格路径不内置重型外部 OCR 二进制，需结合 `/app/work/crops/*_3x.png` 由视觉能力或人工独立实读填入 `observations.json`；（2）当无 Pillow 回退至纯标准库模式时，仅支持非交错 8-bit PNG，不解析 JPEG。

## 三、好效果

> **声明**：以上及下表全部为离线自建光伏合成样例与故障注入的实测结果，非官方隐藏案分。

在本地 Python 3.14 离线环境下，对 `pv-label-refine` 执行 `--help`、零残留沙盒演示 `sandbox/try_offline.py` 与 `tests/` 全部 13 项单元及故障注入测试，结果 **13/13 全通过（0 失败、0 跳过）**，沙盒演示双通道（RGBA 含 0.96% 宽高比微漂移栅格图 + `allowed_files` 受限纯矢量 SVG）均以退出码 `0` 完成，包内 0 文件残留。

| 离线合成测试 / 故障注入用例 | 对应模块与机制 | 实测观测结果 | 判定 |
| --- | --- | --- | --- |
| 中文提问修英文图语言锁 | `detect_target_language` | 自动锁为 `en`（`locked_to_source_language`），未误翻中文 | 通过 |
| 术语表漏译故障注入（缺 1/3） | `compile_edit_plan` | 返回 `partial`，记录 `glossary_translation_incomplete:1` | 拦截 |
| 实验限定语误删故障注入 | `extract_qualifiers` | 拦截删去 `380 K`/`n = 12`/`± 0.4%` 的改稿 | 拦截 |
| 均衡两行换行保护物理单位 | `balanced_two_line_wrap` | 拆为均衡 2 行且 `100 mW/cm²` 未被截断 | 通过 |
| 安全字形折叠 vs 上下标压平 | `scientific_text_equal` | `µ≡μ`/`℃≡°C`/`−≡-` 放行；`CO2`/`cm-3` 判 `sub_superscript_mismatch` | 通过/拦截 |
| RGBA/P/L/JPEG 加载 + 1.2% 漂移 | `audit_raster_candidate` | 白底合成通过，`grid_corr >= 0.88`，记软告警并生成 3× 对比图 | 通过 |
| 整图重画 / 宽高比 >5% 故障注入 | `audit_raster_candidate` | 分别触发 `structural_drift_grid_corr` 与 `aspect_ratio_exceeded` | 拦截 |
| 端到端 CLI 上下标压平注入 | `label_refine_cli.py audit` | CLI 退出码 `2`，`result.json` 标记 `partial` | 拦截 |
| 含软告警交付与缺必交文件注入 | `deliver_outputs` | 软告警保持 `completed`；缺合同文件实算 `all_present=false` 降 `partial` | 通过/拦截 |
| 沙盒双通道全链路（`try_offline.py`） | 栅格 `0.99994` 相关 + SVG 4/4 | 栅格与 SVG 均 `completed`，`allowed_files` 隔离 `report.md` 至 `work` | 通过 |
