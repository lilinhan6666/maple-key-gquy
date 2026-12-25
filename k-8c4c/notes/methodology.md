# 方法与边界规范（`pv-label-refine`）

## 1. 双路由与矢量直通架构

1. **路由 A（全图原生图像编辑）**：适用于全图术语翻译、中英双语排版或 `>5` 处散落标注修改。经 `inspect → plan` 编译锁定语言与术语全量清单的提示词，由平台原生修图生成整图候选，随后经 `audit-only` 无副作用核验、视觉实读与最多 2–3 轮 `repair-prompt` 定向返修收口。
2. **路由 B（`0–1000` 坐标高分局部裁切 + 羽化回贴）**：适用于 1–5 处局部纠错或宽幅横图（`W/H >= 1.8`）细密公式。先用 `grid` 叠加 `0–1000` 坐标网定位，经 `crop` 导出带安全边距的高清局部图送原生修图，再用 `composite` 按边缘线性羽化回贴至原图，确保编辑框外像素 100% 不漂移。
3. **矢量直通通道（`svg-edit`）**：当输入为 `.svg` 时直接操作 `<text>`/`<tspan>` XML 节点，支持多行 `<tspan dy="1.2em">` 与擦除删节点，零栅格损失。
4. **终图外科微修补刀（`lib/pil_patch.py`）**：仅用于最后一公里的纯色底单点残影擦除（自动采样外围 2px 中位 RGB 底色）或单标签重置，绝不覆盖既有合格修改，严禁替代原生编辑做全图覆盖。

## 2. 四场景分治提示词编译规则

| 场景 (`scenario`) | 典型光伏样例 | 提示词与校验约束 |
| --- | --- | --- |
| `typo_fix` | `Pervoskite` → `Perovskite` | `target_language == "en"` 时整段编译为纯英文 Prompt 硬锁语种，禁止附带中文释义导致误汉化 |
| `translate_terms` | `terms.json` 中英全量翻译 | 编号列出全部术语强制 100% 覆盖；EN→ZH 模式仅核验数值与单位保留，绝不对中文译文误报 `qualifier_dropped` |
| `symbol_fidelity` | `Jsc (mA/cm²)`、`CO₂`、`μm`、`cm⁻³` | 宽幅横图（`W/H >= 1.8`）自动展开逐字符拼写引导；核验仅安全折叠 `μ≡µ`/`℃≡°C`/`−≡-`，严守上下标 `CO₂ ≠ CO2` |
| `multiline_erase` | 过长标题两行换行 + 擦除旧水印 | 均衡换行保护 `100 mW/cm²`/`± 0.4%` 原子单位；擦除项强制 0 残影底色无缝还原 |

## 3. 无副作用 64×64 审计与防误杀准则

- **解除鸡生蛋死锁**：`inspect` 与 `plan` 完全支持零像素框启动；`audit-only` 只向 `/app/work/` 输出 `diff_heatmap.png`、`tiles_2x2/`、`crops/*_3x.png`（`BEFORE | AFTER | DIFF` 三联放大条）与 `audit_only_report.json`，绝不向 `/app/output/` 写入 `partial`。
- **统一白底与 5% 容差**：Pillow 读入 `RGBA`/`LA`/索引 `P`/灰度 `L`/JPEG 统一合成纯白 RGB；宽高比漂移 `<= 5%` 时双线性缩放到原图尺寸并记软告警 `dimension_drift_within_5pct`，仅 `> 5%` 判硬失败。
- **非编辑区结构色彩与边缘裁切**：编辑框外扩 `20px` 屏蔽后，在 `64×64` 网格上检查 `grid_corr >= 0.88`、`color_cos >= 0.95`，并附加 `2px` 边缘墨迹裁切检测（软告警 `border_2px_ink_clipping`）。

## 4. 已知边界

- 当运行环境无可用视觉读图/OCR 工具时，通过 `--text-only` 完成像素、结构与契约校验，诚实写入 `visual_verified: false` 与 `UNVERIFIABLE_BITMAP_OCR` 并以 `completed` + `exit 0` 交付。
- 缺失 Pillow 回退至纯标准库模式时仅支持非交错 8-bit PNG，且 `pil_patch` 的文字重绘需依赖 Pillow `ImageDraw`。
