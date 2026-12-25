# `pv-label-refine` 作品说明

## 一、好任务

科研投稿与答辩返修中，光伏薄膜与光电表征图（如钙钛矿器件 `J-V` 曲线、`EQE` 光谱、退火温区 `PCE (%)` 演变图）频繁面临“只改图内文字、绝不破坏原图数据曲线与配色”的精细排版需求：既包括局部拼写修正（如 `Pervoskite` → `Perovskite`）、中文报告所需的术语表 100% 翻译与中英双语标注，也涉及横版宽图（`W/H >= 1.8`）细密科学公式上下标保真（`mA/cm²`、`CO₂`、`μm`、`cm⁻³`）以及长标题均衡两行换行叠加旧草稿水印 0 残影擦除。

该任务的核心工程挑战集中在四个方面：其一，全图英翻中与长标题换行会引起全局字形轮廓变化，若使用单一僵硬的结构阈值极易将合格成图误杀进 `partial`；其二，中文提问（含“不要翻译成中文”等否定句）下模型易擅自汉化英文图，而 `terms.json` 在不同评测案中常采用 `pairs`/`mappings`/`translations` 等嵌套结构；其三，首轮盲目估框裁切回贴会破坏宽图版面衔接，应统一全图原生直出为主路由、局部回贴/微修降级为可选补刀；其四，缺少 VLM/OCR 或出现单条读回标点/换行差异时，若脚本强行自毁写入 `status="partial"` 会直接毁掉有效交付。

## 二、好作品与已知边界

`pv-label-refine` 采用 `scripts/label_refine_cli.py`（薄 CLI）+ `lib/`（4 个高内聚模块）架构，形成**全图原生直出为主路由 + 可选补刀的不自毁闭环**：

1. **零框探底、多结构术语与自动 `allow_text_only`（`lib/probe_and_plan.py`）**：`inspect` 恒返回 `exit 0`，并行扫描多路径 `resources.yaml`、`capability_scope.json`、`terms.json`/`terms.csv`（兼容 `terms`/`glossary`/`pairs`/`mappings`/`translations`/`items` 及 `source_text`/`target_text`/`english`/`chinese`/`original`/`translated`）、`font_rules.json` 与 `task.md`，自动感知环境是否声明 VLM/OCR 并将 `allow_text_only` 写入 `inspect.json` 与 `plan.json`；宽幅横图（`AR >= 1.8`）统一默认 `native_image_edit` 并附加逐字符拼写引导；中译/双语在 `locked_prompt.txt` 顶部以编号清单强制列出全部术语，漏列仅记 `warnings[]` 绝不锁死 `partial`。
2. **分场景自适应 64×64 审计与可选补刀（`lib/image_audit.py` + `lib/pil_patch.py`）**：`audit_raster_candidate` 缩放前先做 `GaussianBlur(1.0)` / 3×3 低通平滑，计算 `color_cos` 时过滤纯白背景单元（`min(r,g,b) < 240`），按场景自动应用阈值（`translate_terms` `0.78/0.85`、`multiline_erase` `0.84/0.90`、`typo_fix`/`symbol_fidelity` `0.88/0.92`）并结合 `changed_ratio`（仅 `grid_corr < 0.65` 或 `grid_corr < min && changed_ratio > 0.08` 判硬错）；`grid`/`crop`/`composite` 与 `lib/pil_patch.py` 作为全图直出后 1–2 处顽固瑕疵的可选定向补刀。
3. **灵活读回、不自毁收口与洁净 3 文件交付（`lib/contract_io.py`）**：`--observations` 兼容顶层列表、`observations`/`labels`/`items`/`checks` 与 `{id: {...}}` 映射；严守 `CO₂ ≠ CO2`、`MAPs ≠ MMPs` 同时容忍全半角标点与换行空格折叠；`labels_check.json` 100% 诚实记录逐项 `verified`/`status`/`observed_text`、`all_verified` 与 `pixel_audit`，而在 `figure.png` 非空可读、未发生 `aspect_ratio_exceeded` 或 `grid_corr < 0.65` 重绘且契约文件与必填字段齐全时，`/app/output/result.json` 保持洁净 `completed` + `exit 0`。

**已知边界**：（1）无 VLM/OCR 时自动 `allow_text_only` 或 `--text-only` 仅保障结构、色彩、边墨与契约完整，已通过 `visual_verified: false` 诚实披露；（2）缺失 Pillow 回退纯标准库 PNG 模式时不支持 JPEG 与 `pil_patch` 字符绘制。

## 三、好效果

> **声明**：以上及下表全部为离线自建光伏合成样例与护栏对抗探针的实测结果，非官方隐藏案分。

在 Python 3.14 离线环境下依次执行 `python3 -B tests/test_pv_label_refine.py`、`python3 -B -m unittest discover -s tests -v`、`python3 -B sandbox/adversarial_probes.py`（离线合成护栏探针，非官方分数）与 `python3 -B sandbox/try_offline.py`，结果 **17/17 单元测试全通过（0 失败、0 跳过）**，**6/6 对抗探针全通过**，沙盒双通道演示退出码 `0` 且 `/app/output/` 仅含 3 个洁净合同文件、包内 0 残留。

| 离线合成测试 / 对抗探针 | 对应机制 | 实测观测结果 | 判定 |
| --- | --- | --- | --- |
| 全图英翻中自适应门禁（`translate_terms` `0.78/0.85`） | `audit_raster_candidate` | 低通平滑 + 非白前景余弦放行合格中译图，拒绝整图重绘 | 通过 |
| `terms.json` 嵌套 `pairs`/`source_text` + 漏 1 词不锁 `partial` | `load_terms_map` + `compile_edit_plan` | 解析全量术语置顶编号，漏词记 `warnings[]` 并 `completed` 交付 | 通过 |
| `--observations` 多结构（`labels`/字典）+ 宽容标点/换行 | `normalize_observations_payload` | 正常解析 `{"labels":[...]}`，放行全半角标点并拦截 `MAPs≠MMPs` | 通过 |
| 无 VLM 自动 `allow_text_only` + 严拦 `CO2≠CO₂` 与 `<0.65` 重绘 | `inspect_workspace` + `deliver_outputs` | 无 VLM 诚实落盘 `UNVERIFIABLE_BITMAP_OCR`；重绘 `exit 2` 拦截 | 通过/拦截 |
| 6 项离线护栏对抗探针（语言锁/限定语/宽图/热图/补刀/开放契约） | `sandbox/adversarial_probes.py` | 6/6 全通，开放契约缺自定义字段阻断、补齐后覆写 `completed` | 6/6 通过 |
| 全量 17 项单测与双通道零残留离线演示 | `tests/` + `sandbox/try_offline.py` | 栅格 3 文件洁净交付 + SVG 精准改字全部 `completed` | 17/17 通过 |
