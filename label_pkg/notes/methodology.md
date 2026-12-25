# 方法与边界规范（`pv-label-refine`）

## 1. 全图原生直出主路由 + 可选补刀架构

1. **首选主路由（全图原生图像编辑直出）**：覆盖全部 4 类栅格场景（1–5 处定点纠错、全图术语翻译/中英双语、横版宽图 `W/H >= 1.8` 公式修正、长标题两行换行+阈值擦除）。经 `inspect → plan` 编译锁定语言、顶部编号全量术语清单与宽图逐字符拼写引导的 `locked_prompt.txt`，直接将 `/input/original.png` 与提示词送平台原生修图生成 `/app/work/candidate_r1.png`，严禁首轮盲目估框裁切回贴。
2. **可选定向补刀（`repair-prompt` / `grid → crop → composite` / `patch`）**：仅当全图直出后经 `audit-only` + VLM 实读确认仍有 1–2 处顽固局部字形错拼或擦除残影时启用；在当前最佳候选图上局部收敛，避免推倒重来引入新回归。
3. **矢量直通通道（`svg-edit`）**：输入为 `.svg` 时直接操作 `<text>`/`<tspan>` XML 节点，支持多行 `<tspan dy="1.2em">` 与擦除删节点，零栅格损失。

## 2. 四场景分治提示词与多结构术语解析

| 场景 (`scenario`) | 典型光伏样例 | 提示词与自适应门禁 |
| --- | --- | --- |
| `typo_fix` | `Pervoskite` → `Perovskite` | `target_language == "en"` 编出纯英文 Prompt 零汉字泄露；默认 `grid_corr >= 0.88`、`color_cos >= 0.92` |
| `translate_terms` | `terms.json` 中英全量翻译 | 兼容 `terms`/`glossary`/`pairs`/`mappings`/`translations`/`items` 及 `source_text`/`target_text`/`english`/`chinese`/`original`/`translated`；顶部编号全量清单；默认 `grid_corr >= 0.78`、`color_cos >= 0.85`；漏词记 `warnings[]` 不锁死 `partial` |
| `symbol_fidelity` | `Jsc (mA/cm²)`、`CO₂`、`μm`、`cm⁻³` | 宽幅横图（`W/H >= 1.8`）附带逐字符拼写引导；严格拦截 `CO₂ ≠ CO2`、`MAPs ≠ MMPs`，宽容全半角标点与换行空格折叠；默认 `grid_corr >= 0.88`、`color_cos >= 0.92` |
| `multiline_erase` | 过长标题两行换行 + 擦除旧水印 | 均衡换行保护原子单位，擦除区 0 残影；默认 `grid_corr >= 0.84`、`color_cos >= 0.90` |

## 3. 分场景自适应 64×64 审计与防误杀准则

- **低通预处理 + 非白前景色彩余弦**：缩放至 `64×64` 前先执行 `GaussianBlur(1.0)`（无 Pillow 时回退 3×3 均值滤波）平滑细微抗锯齿偏移；计算 `color_cos` 时过滤纯白背景单元（`min(r,g,b) < 240`，全白时退回全网格）。
- **`changed_ratio` 二次护栏**：同步计算最大 RGB 通道差 `> 25` 的像素占比 `changed_ratio`；仅当 `grid_corr < 0.65` 或（`grid_corr < grid_corr_min` 且 `changed_ratio > 0.08`）时判 `structural_drift_grid_corr` 硬错，其余轻微偏移记入 `warnings[]` 放行。
- **不自毁洁净收口**：`audit-only` 只写 `/app/work/` 不污染 `/app/output/`；`audit` 在 `figure.png` 非空可读、未发生 `aspect_ratio_exceeded` 或 `grid_corr < 0.65` 重绘且合同文件与必填字段齐全时保持 `status: "completed"` 与 `exit 0`，同时在 `labels_check.json` 100% 诚实记录逐项 `verified`/`status`/`observed_text`、`all_verified` 与 `pixel_audit`。

## 4. 已知边界

- `inspect` 自动检测 `resources.yaml` / `capability_scope.json` 是否声明 VLM/OCR 工具；未声明时自动写入 `allow_text_only: true`，无观测读回时透明记录 `visual_verified: false` 与 `UNVERIFIABLE_BITMAP_OCR`。
- 缺失 Pillow 回退至纯标准库 PNG 模式时仅支持非交错 8-bit PNG，且 `pil_patch` 的文字重绘需依赖 Pillow `ImageDraw`。
