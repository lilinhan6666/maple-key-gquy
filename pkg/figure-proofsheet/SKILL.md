---
name: figure-proofsheet
description: 生物医学与科研图表文字校对、术语翻译与排版工具：优先采用全画幅图像编辑模型直改（光栅图）与原生 SVG XML 节点精改（矢量图），支持字符级保真、单语/双语锁定、盲读视觉核验与洁净交付。
---

# 生物医学科研图表校对（Figure Proofsheet）

用于在**零篡改数据曲线、误差棒、显著性括号、图例色标与坐标几何**的前提下，完成临床检验图、药理曲线、机制路径与实验图表的标签错拼修正、词表翻译、公式上下标精修与授权删除。
严格保持目录隔离：`/input` 只读，`/app/work` 存放盘点、提示词、审图瓦片与读回记录，`/app/output` 仅交付合同声明产物与 `result.json`（默认洁净 3 文件：`figure.png`、`labels_check.json`、`result.json`；**严禁向 `/app/output/` 倾倒未请求的 `report.md`、`audit.csv` 或 `reproduce.py`**）。

## Harbor 时间与请求预算

在 **64 请求 / 900 秒**内安排以下工作。前 2–3 步完成只读盘点、核对台账并提交首轮全画幅直改，脚本可在一次工具调用中顺序执行。

| 环节 | 请求上限 | 时间上限 | 产物 |
| --- | ---: | ---: | --- |
| 盘点、编译与首轮直改 | 12 | 300 秒 | 核定输入与语言，取得完整 `candidate.png` |
| 放大盲读与像素检查 | 16 | 180 秒 | 逐项实读，列出错字、残墨与曲线问题 |
| 最多 2 轮定向返修 | 24 | 300 秒 | 每轮只改失败处，更新条图并重读 |
| 发布与独立复核 | 12 | 120 秒 | 检查合同、收据和输出清单 |

返修前确认仍留有最后 120 秒。无需返修时直接进入交付。

## 1. 只读盘点与规范建账

```sh
TOOLBOX=/skills/weekly-skill
[ -f "$TOOLBOX/proof.py" ] || TOOLBOX=.
python3 -B "$TOOLBOX/proof.py" inspect
```

逐项核对 `/input/case.json`、`task.md`、`capability_scope.json`、`font_rules.json`、`terms.json`/`terms.csv` 与 `/app/work/figure_digest.md`（脱敏展示 `EDIT`/`VISION` 能力与环境变量指针，不泄露明文密钥）。

- **语言模式硬锁**：输出语种仅由 `capability_scope.json`（`requested_language_mode`/`language_mode`/`output_language`/`target_language`/`language_order`）与 `case.json` 决定；严禁因 `task.md` 为中文而擅译英文锁定图。
- **单语模式**（`en`/`zh`）：彻底替换原文字，不遗留另一种语言的括号释文；`keep_as_english`/`protected_terms` 缩写原样保留；原图未出现的词表条目记 `"not_in_figure": true`。
- **单图双语**（`zh-en`/`en-zh`）：按 `language_order` 在同一锚点上下成对排布（显式登记 `zh-en` 或 `en-zh`，以锁定顺序为准），不擅自生成额外语种文件。
- **分版输出**：仅当 `output_contract` 显式声明多语种独立文件时，才分别生成对应版本。

**流程图逐处登记**。同一词在起点、分支、图例出现三次就登记三行，各用独立的 `key` 与原图像素 `box`。右、下边界不含在框内。受保护缩写逐处列为 `keep`（别名 `retain`），删除用 `erase`（别名 `delete`）。缺席项 `not_in_figure: true` 只入台账，不写进编辑指令，严禁补画。
仅在明确核准的有框 `replace` 行使用 `override_protected: true`。例如只把试验组的 IL-6 改为 IL-8，对照组 IL-6 仍列为 `keep`，全局 `protected_terms` 保留 IL-6。无框或删除不可覆写，单位、剂量、语种仍锁定。

基于真实图面编写 `/app/work/figure.json`（禁止直接提交未审阅的 `figure.starter.json`），随后编译编辑台账与指令：

```json
{"artwork": "panel.png", "language": "en", "scenario": "targeted_typo",
 "labels": [{"key": "title", "action": "replace", "original": "Serum markr (μg/mL)", "replacement": "Serum marker (μg/mL)"}]}
```

```sh
TOOLBOX=/skills/weekly-skill
[ -f "$TOOLBOX/proof.py" ] || TOOLBOX=.
python3 -B "$TOOLBOX/proof.py" prompt-compile
```

## 2. 字符保真、排版避让与删除细则

| 核对维度 | 严禁混用 / 硬约束 |
| --- | --- |
| 易混字符 | `0`/`O`、`l`/`1`、`α`/`a`、`μ` (`U+03BC`)/`µ` (`U+00B5`)、`×`/`x`、`−` (`U+2212`)/`-`、`≤`/`<`、`°C`/`℃` |
| 化学与临床单位 | 逐码位保留 `CO₂`（非 `CO2`）、`10⁻³`、`IC₅₀`、`μg/mL`、`nM`、`pH 7.4`、`n = 6`、`p < 0.05`，不得删减剂量/时间点/限定词 |
| 语义折行 | 长标题仅在语义边界均衡折成两行；严禁拆分「数值+单位」、`(n = 6)`、`p < 0.05`、`2 × 10⁻³ μM`、`CO₂` |
| 轴与标注避让 | 保持纵轴/旋转轴文字角度与基线不变，严格避让指示箭头、标注线、误差棒、图例框与显著性星号 |
| 洁净删除 | 仅擦除授权删除的旧标签或阈值线文字，同步清理遗留的孤立分隔符（`/`、`\|`、`·`、`—`、空括号、尾逗号），无残墨与补丁白框 |

**拥挤时按四步调整，限定词零删减**。先利用同一标题带或节点内留白，再微调字距与行距，随后按语义均衡折成两行，最后等比缩至允许的最小字号。仍放不下就标注待核，不得截词、压扁字形或覆盖数据。
数值与单位间留空格，如 `5 mg/L`、`37 °C`。百分号、千分号、角度符号 `%` / `‰` / `°` 紧贴数值，如 `95%`、`2‰`、`45°`。沿用核准原文的精确码位。
双语上下两行作为一个整体居中，次语种小 1–2 pt（约为主语种的 85%）。纵轴或旋转轴整体沿原方向排布。横版宽图核对首尾刻度、负指数和下标。

| 场景 (`scenario`) | 核心策略 | 建议结构/色彩参考 |
| --- | --- | ---: |
| `targeted_typo` | 仅修正命名错拼，保持锁定语种、刻度与周边文字零变动 | `0.88` / `0.92` |
| `glossary_translate` | 严格按确认词表逐项翻译，原样保留 `keep_as_english` 术语 | `0.78` / `0.85` |
| `formula_fix` | 锁定宽幅宽高比与坐标基线，逐码位核对上下标、希腊字母与正负号 | `0.88` / `0.92` |
| `long_title_and_delete` | 长标题语义均衡折行，授权阈值彻底擦除并清理孤立分隔符 | `0.84` / `0.90` |

## 3. 主路线：全画幅直改（光栅） / 原生 XML 精改（SVG）

- **#1 光栅图主路线（PNG/JPEG）**：直接将未修改原图与 `/app/work/edit_prompt.md`（或填入下述中文生物医学编辑模板）提交至 `EDIT` 图像编辑模型，完整返回画幅存为 `/app/work/candidate.png`。默认保留模型全画幅成图，**不启用无条件 45% 局部贴片拼合**。

> 请在严格保持原科研图表宽高比、坐标轴刻度、纵轴旋转方向、数据曲线、误差棒、显著性括号、指示箭头、配色与所有未列文字完全不变的前提下，仅执行以下编号修改（切勿在图面绘制编号或引号）：
> (1) 在【区域/锚点】将精确文字「原文本」替换为「目标文本」，匹配同级字体、字重、颜色、字号与基线，按指定语义换行，完整保留上下标、希腊字母与临床单位码位；
> (2) 彻底擦除【区域】的「待删文本」及孤立分隔符，无缝重建局部背景底纹，不留残墨或白框。
> 输出严格锁定【目标语言模式】，原样保留受保护英文缩写【protected_terms】，严禁添加水印或额外标注。

- **#1 矢量图主路线（SVG）**：通过 `_vector.py` 精改原生文字节点，执行 `python3 -B "$TOOLBOX/proof.py" finalize` 与 `python3 -B "$TOOLBOX/audit_labels.py"`，重读序列化后的 XML 核验文字，人工另查字形和间距。
- **可选降级路线（仅在 `capability_scope.json` 允许且直改连续失败时启用）**：若微小上下标或密集汉字经 2 轮直改仍糊字，可先请模型仅擦除旧字存为 `/app/work/clean.png`，执行 `python3 -B "$TOOLBOX/proof.py" touch-up --clean /app/work/clean.png` 定点排字（`NotoSansCJK*.ttc` 默认简体字面 `index=2`），再用 `--revision /app/work/touched.png` 核验；仅当 `case.json` 显式声明 `local_composite: true` 且 `capability_scope` 未禁用时才允许局部拼合。

## 4. 盲读核验、≤2 轮返修与洁净交付

```sh
TOOLBOX=/skills/weekly-skill
[ -f "$TOOLBOX/proof.py" ] || TOOLBOX=.
python3 -B "$TOOLBOX/proof.py" audit-only
```

1. **盲读检查**。先看 `diff_heatmap.png`、2×2 象限 `audit_tiles/` 和带上下文的 3× 条图 `audit_strips/`。宽图另看左右边条。以 `strips/` 中间栏对应的最终交付像素为准，先独立盲抄，再与 `ledger.json` 逐码位、逐行比对。详见[排版手册](playbooks/typography_and_prompts.md)。
2. **≤2 轮定向返修**。仅处理错拼、缺译、残影、断线、折行压线等失败处，锁定已核准文字和曲线。每轮重跑审图，重新盲读。
3. **记录实读**。`audit-only` 与 `diff-strip` 自动生成 `/app/work/readback_template.json`，兼容原 `observations.json`。把空模板另存为 `readback.json`，填写 `observed_text`，确认删除后才填 `erased: true`，不确定就留 `null`。缺席行保留 `not_in_figure: true`。
4. **绑定最终图**。也可直接写简洁字典 `{"title": "Serum marker (μg/mL)", "old": {"erased": true}}` 或列表。省略哈希自动绑定本次最终图。提供哈希时须与最终图及对应条图一致，改过像素的拼合前哈希已过期。

```sh
TOOLBOX=/skills/weekly-skill
[ -f "$TOOLBOX/proof.py" ] || TOOLBOX=.
python3 -B "$TOOLBOX/proof.py" finalize --review /app/work/readback.json
python3 -B "$TOOLBOX/audit_labels.py" --stage /app/work
```

- 无视觉环境且允许 `allow_text_only` 时，执行 `python3 -B "$TOOLBOX/proof.py" finalize --text-only`。无实读的文字项记 `actual_text: null`、`actual_text_source: "unobserved"`，不得用计划文字代填。
- 合同还缺字段时按 `output_contract_check.needs_agent_mapping` 核定值，执行 `python3 -B "$TOOLBOX/proof.py" --finalize-values /app/work/contract_values.json` 后重跑独立复核。补字段不改变图面核验结论。
- **交付终检**。默认只交付 `figure.png`、`labels_check.json`、`result.json`。光栅图仅当 `all_verified: true`、`visual_verified: true`、`blocking_defects: []` 同时满足才记 `completed`。可编辑 SVG 以精确 XML 核验为准。
- 无视觉读回、`--text-only`、哈希过期、漏读或错读、像素阻断缺陷均记 `needs_review`，检查 `uncertainty` 和 `warnings`。两种有效交付均为 `contract_valid: true`、`all_present: true`，发布和独立审计均以退出码 `0` 返回。详见 [USAGE.md](USAGE.md)。

## 5. 异常拦截与恢复准则

相关性 `grid_corr < 0.65`、宽高比漂移 `> 5%`、违反局部像素锁、缺文件或合同无效会阻止发布，退出码为 `2`。轻度漂移 `> 2%` 至 `5%` 提醒检查边缘。四类像素缺陷会阻止签收为 `completed`，详见[核验手册](playbooks/verification.md)。

| 情况 | 处理 |
| --- | --- |
| 无编辑模型 | 可编辑 SVG 走 XML 路线。光栅图若无合法候选图，保留盘点与提示词并说明缺口，禁止用原图冒充修订稿。 |
| 图面模糊 | 先看 3× 中栏和相邻节点，索取清晰源图或定向返修。无法确认的槽留空。 |
| 词表冲突 | 记录冲突词、位置和来源，核准后重新编译，不猜译、不绕过语言锁。 |
| 2 轮返修仍未过关 | 停止重绘。合同有效且通过硬门禁时完整交付 `needs_review`，列出未决项。硬阻断则报告原因，保留工作证据。 |

永远从原图和核准计划修正根因，不手改收据。按[交付手册](playbooks/delivery.md)复查文件清单与证据。
