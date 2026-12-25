---
name: pv-label-refine
description: 科研图文字修正与中英双语排版：全图原生直出为主路由（覆盖 4 大栅格场景）+ SVG 纯矢量精准改字、分场景自适应 64×64 审计、可选局部裁切回贴/Pillow 微修补刀及不自毁洁净 3 文件契约交付。
---

# `pv-label-refine` · 科研图文字修正与中英双语排版

面向光伏薄膜与光电材料表征图的文字修正与中英双语排版工作流：对**全部 4 类栅格场景统一以「全图原生图像编辑直出」为唯一首选主路由**（矢量 `.svg` 直走 `<text>` 原位改字），先通过分场景自适应无副作用审计与视觉独立实读定位顽固局部瑕疵，**仅在全图直出后确认某 1–2 处局部字形或擦除残影未过关时**，才启用 `grid → crop → composite` 或 `patch` 做定向补刀；最终通过不自毁洁净 3 文件契约收口。

## 一、主路由策略与 64 轮 / 900 秒预算节奏

| 场景特征 | 首选路由 | 核心原则 |
| --- | --- | --- |
| 原图为 `.svg` | 矢量直通：`plan → svg-edit → audit` | `<text>`/`<tspan>` 原位改字，零栅格重采样 |
| 全部 4 类栅格场景（1–5 处定点纠错、全图术语中译/双语、宽幅横图 `W/H >= 1.8` 公式修正、长标题两行换行+阈值擦除） | **唯一首选主路由（全图原生直出）**：`inspect → plan → 全图原生编辑 → audit-only → 读回/返修 → audit` | 将 `/input/original.png` 与 `/app/work/locked_prompt.txt` 一次性送平台原生修图出 `/app/work/candidate_r1.png`，严禁首轮盲目估框裁切回贴 |
| 全图直出并经 `audit-only` + VLM 实读确认某 1–2 处顽固局部字形/擦除残影未过关 | **可选定向补刀**：`repair-prompt`（2–3 轮）或 `grid → crop → 局部修图 → composite` / `patch` | 在当前最佳候选图上局部收敛，保护其他已通过标签零回退 |

| 阶段 | 建议轮次 / 耗时 | 关键动作与产出 |
| --- | --- | --- |
| 1. `inspect` 只读探底 | 1–4 轮 / ≤60s | 扫描原图、`resources.yaml`、`capability_scope.json`、`terms.json`/`terms.csv`、`font_rules.json`、`task.md`，自动感知 `allow_text_only` 并写出 `inspect_digest.md`、`plan.starter.json`、`locked_prompt.txt`（恒 `exit 0`） |
| 2. `plan` 零框编译 | 5–12 轮 / ≤120s | 零像素框直接编译语言锁 + 顶部全量编号术语清单 + 宽图逐字符拼写引导，写出 `/app/work/plan.json` 与 `/app/work/locked_prompt.txt` |
| 3. 全图原生直出 + `audit-only` + 读回返修 | 13–46 轮 / ≤460s | 全图原生修图出 `candidate_r1.png` → 分场景自适应 `audit-only` 输出热图/`2×2` 切片/`3×` 对照条 → VLM 实读；仅在确有顽固局部未过关时用 `repair-prompt`、`crop+composite` 或 `patch` 补刀 |
| 4. `audit` 单步收口 | 47–60 轮 / ≤200s | `--native-edit <终图> --observations <读回.json>`（无 VLM 自动启用 `allow_text_only` 或显式 `--text-only`）一次完成审计、诚实 `labels_check.json` 与洁净 `/app/output/` 交付 |

## 二、标准命令块与平台工具闭环

### 1. 只读探底与零框计划编译

```sh
PKG=/skills/weekly-skill
[ -d "$PKG/scripts" ] || PKG=.
python3 -B "$PKG/scripts/label_refine_cli.py" inspect --input-dir /input --work-dir /app/work
```

阅读 `/app/work/inspect_digest.md` 与 `/app/work/plan.starter.json`，结合 `/input/task.md`（及 `/input/terms.json`）补全编辑项后编译正式计划（零像素框即可启动，无需先画框）：

```sh
PKG=/skills/weekly-skill
[ -d "$PKG/scripts" ] || PKG=.
python3 -B "$PKG/scripts/label_refine_cli.py" plan \
  --input-dir /input --work-dir /app/work --spec /app/work/spec.json
```

### 2. 首选主路由：全图原生直出（覆盖 4 大栅格场景）

1. **探测环境工具**：查看 `inspect_digest.md` 解析出的 `resources.yaml`（依次探测 `/app/environment/resources.yaml`、`/input/environment/resources.yaml`、`inbox/environment/resources.yaml`）、`vlm_ocr_detected` / `allow_text_only` 以及当前会话挂载的图像编辑与读图工具。
2. **全图原生编辑直出（4 大场景唯一首选）**：直接将 `/input/original.png` 与 `/app/work/locked_prompt.txt` 完整原文提交平台原生图像编辑工具，锁定原图纵横比与分辨率，结果存为 `/app/work/candidate_r1.png`。
   - 无论 1–5 处局部错字、全图术语翻译、横版宽图（`W/H >= 1.8`）公式修正还是长标题换行+阈值擦除，**首轮一律走全图原生直出**，严禁首轮盲目估框做 `crop + composite` 破坏版面衔接。
3. **SVG 矢量直通**（当原图为 `.svg` 时无损原位改字，跳过栅格修图）：

```sh
PKG=/skills/weekly-skill
[ -d "$PKG/scripts" ] || PKG=.
python3 -B "$PKG/scripts/label_refine_cli.py" svg-edit --plan /app/work/plan.json --work-dir /app/work
```

### 3. 无副作用分场景审计、VLM 独立实读与可选补刀闭环

先执行 `audit-only`（只写 `/app/work/`，**绝不触碰 `/app/output/`**）。脚本自动从 `plan.json` 推断场景并应用低通平滑 + 非白前景色彩余弦 + `changed_ratio` 门禁，输出 `diff_heatmap.png`、`tiles_2x2/`、`crops/*_3x.png`（`BEFORE | AFTER | DIFF` 三联条）：

```sh
PKG=/skills/weekly-skill
[ -d "$PKG/scripts" ] || PKG=.
python3 -B "$PKG/scripts/label_refine_cli.py" audit-only \
  --plan /app/work/plan.json --candidate /app/work/candidate_r1.png --work-dir /app/work
```

随后按以下顺序完成核验与按需收敛：
1. **独立视觉实读**：调用平台 VLM/读图工具读取 `candidate_r1.png`、`tiles_2x2/`、`crops/*_3x.png` 与 `diff_heatmap.png`，按实际像素逐字抄录至 `/app/work/observations.json`（严禁照抄 `target_text`），重点核查上下标（`CO₂`/`mA/cm²`/`cm⁻³`）、专名拼写（如 `MAPs` vs `MMPs`）、实验限定语及擦除区残影。
2. **第 2–3 轮定向返修**：若实读发现个别错拼/漏译/压平上下标，将结果写入 `/app/work/labels_check_r1.json`，编译仅针对失败项的 `repair-prompt`，在**当前最佳候选图**上定向修复：
   ```sh
   PKG=/skills/weekly-skill
   [ -d "$PKG/scripts" ] || PKG=.
   python3 -B "$PKG/scripts/label_refine_cli.py" repair-prompt \
     --plan /app/work/plan.json --labels-check /app/work/labels_check_r1.json \
     --audit-report /app/work/audit_only_report.json --round 2 --work-dir /app/work
   ```
3. **可选局部定向补刀（仅限全图直出后确有 1–2 处顽固局部未过关）**：
   - 顽固局部字形/公式错拼：叠加 `grid`（`0–1000`）定位该 1–2 处坐标 → `crop` 导出高分局部图送原生修图 → `composite` 羽化回贴到**当前最佳候选图**：
     ```sh
     PKG=/skills/weekly-skill
     [ -d "$PKG/scripts" ] || PKG=.
     python3 -B "$PKG/scripts/label_refine_cli.py" grid --image /app/work/candidate_r1.png --work-dir /app/work
     python3 -B "$PKG/scripts/label_refine_cli.py" crop --image /app/work/candidate_r1.png --id eq1 \
       --bbox 120,760,460,910 --bbox-unit grid_1000 --work-dir /app/work
     python3 -B "$PKG/scripts/label_refine_cli.py" composite --base /app/work/candidate_r1.png \
       --edited-crop /app/work/local_crops/eq1_edited.png \
       --meta /app/work/local_crops/eq1_crop.meta.json --out /app/work/candidate_final.png
     ```
   - 纯色背景极小擦除残影或单处数字微调：使用 `patch` 在终图上局部无损手术：
     ```sh
     PKG=/skills/weekly-skill
     [ -d "$PKG/scripts" ] || PKG=.
     python3 -B "$PKG/scripts/label_refine_cli.py" patch \
       --candidate /app/work/candidate_r2.png --patches /app/work/patches.json --out /app/work/candidate_final.png
     ```
4. **复验确认**：每次返修或补刀后重跑一次 `audit-only` 并复读改动区，更新 `observations.json`。

### 4. 单步最终交付（不自毁洁净 `/app/output/`）

```sh
PKG=/skills/weekly-skill
[ -d "$PKG/scripts" ] || PKG=.
python3 -B "$PKG/scripts/label_refine_cli.py" audit \
  --input-dir /input --work-dir /app/work --output-dir /app/output \
  --plan /app/work/plan.json --native-edit /app/work/candidate_final.png \
  --observations /app/work/observations.json
```

- `--observations` 兼容顶层列表、`observations`/`labels`/`items`/`checks` 键以及 `{id: {observed_text:...}}` 字典格式；
- 若环境未声明 VLM/OCR，`inspect`/`plan` 自动写入 `allow_text_only: true`（或显式传 `--text-only`），输出 `visual_verified: false` 与 `UNVERIFIABLE_BITMAP_OCR` 并以 `completed` + `exit 0` 诚实交付；开放契约含自定义顶层字段时追加 `--finalize-values /app/work/contract_values.json`。

## 三、最小 JSON 配置骨架（直接照抄）

### `/app/work/spec.json`（零框直出起步）

```json
{
  "source_language": "en",
  "target_language": "en",
  "instruction": "Fix typo and unit symbols on PV J-V plot without translating English labels",
  "edits": [
    {"id": "title", "action": "edit", "scenario": "multiline_erase",
     "region": "top_title",
     "source_text": "Pervoskite Solar Cell J-V Curves at 380 K (n = 12)",
     "target_text": "Perovskite Solar Cell J-V Curves at 380 K (n = 12)",
     "max_lines": 2, "max_line_chars": 34},
    {"id": "yaxis", "action": "edit", "scenario": "symbol_fidelity",
     "region": "left_y_axis",
     "source_text": "Jsc (mA/cm2)", "target_text": "Jsc (mA/cm²)"},
    {"id": "device_id", "action": "keep",
     "source_text": "PV-007 (AM 1.5G)"},
    {"id": "old_note", "action": "erase",
     "source_text": "DRAFT v1", "region": "bottom_right"}
  ]
}
```

### `/app/work/observations.json` 与 `/app/work/patches.json`

```json
{"observations": [
  {"id": "title", "observed_text": "Perovskite Solar Cell J-V Curves\nat 380 K (n = 12)", "erased": false},
  {"id": "yaxis", "observed_text": "Jsc (mA/cm²)", "erased": false},
  {"id": "device_id", "observed_text": "PV-007 (AM 1.5G)", "erased": false},
  {"id": "old_note", "observed_text": "", "erased": true}
]}
```

```json
{"patches": [
  {"op": "erase_spot", "bbox": [720, 840, 940, 930], "bbox_unit": "grid_1000"}
]}
```

## 四、分场景自适应门禁与故障降级表

- **语言与术语保护**：`target_language == "en"` 编出纯英文 Prompt 零汉字泄露；中译/双语在 `locked_prompt.txt` 顶部以编号清单强制列出**全部** `terms.json` 条目（支持 `terms`/`glossary`/`pairs`/`mappings`/`translations`/`items` 嵌套结构），漏列 1 词仅记 `warnings[]` 不锁死交付。
- **文本校验**：严守上下标（`CO₂ ≠ CO2`）与英文拼写（`MAPs ≠ MMPs`），同时容忍全半角标点（`：`/`:`、`（`/`(`、`）`/`)`、`，`/,`）及单行/多行换行空格折叠差异。
- **不自毁收口原则**：`labels_check.json` 100% 诚实记录每条 `verified`/`status`/`observed_text`、`all_verified` 与 `pixel_audit`；只要 `figure.png` 非空可读、未发生 `aspect_ratio_exceeded` 或 `grid_corr < 0.65` 毁灭性重绘且合同必需文件与字段齐全，`/app/output/result.json` 保持 `status: "completed"` + `exit 0`（仅落盘洁净 3 文件，草稿留在 `/app/work/`）。

| 场景 / 故障现象 | 判定与分场景门禁 | 恢复动作 |
| --- | --- | --- |
| `translate_terms`（全图 `zh`/`bilingual` 翻译） | `grid_corr >= 0.78`、`color_cos >= 0.85`（低通平滑 + 非白前景） | `audit-only` 过线即放行；仅在 `grid_corr < 0.65` 或 `changed_ratio > 0.08` 触发硬警报 |
| `multiline_erase`（长标题换行 + 擦除） | `grid_corr >= 0.84`、`color_cos >= 0.90` | 残影可用 `patch` 局部无损去除，不重绘全图 |
| `typo_fix` / `symbol_fidelity`（局部纠错/公式） | `grid_corr >= 0.88`、`color_cos >= 0.92` | `changed_ratio <= 0.08` 轻微偏移仅记 `warnings[]`；顽固局部可走 `crop+composite` 补刀 |
| `aspect_ratio_exceeded`（`> 5%`）或 `grid_corr < 0.65` 整图重绘 | 硬失败（`partial` / `exit 2`） | 锁定原图尺寸与提示词重新全图生成 |
| `missing_required_deliverables` / `missing_contract_fields` | 硬失败（`partial` / `exit 2`） | 补齐必交文件或用 `--finalize-values` 叠加自定义字段后覆写重跑 |
| `glossary_translation_incomplete` / 单条 VLM 读回差异 / `UNVERIFIABLE_BITMAP_OCR` | 诚实记入 `labels_check.json` 与 `warnings[]` | 优先通过 `repair-prompt` 修复；有效成图收口时绝不自毁翻成 `partial` |

详见算法说明 [methodology.md](notes/methodology.md) 与契约故障手册 [contracts_recovery.md](notes/contracts_recovery.md)。
