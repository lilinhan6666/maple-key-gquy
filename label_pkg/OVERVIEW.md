# `pv-label-refine` 总览

面向光伏薄膜与光电材料表征场景的科研图文字修正与中英双语排版 Skill 包。以**全图原生图像编辑直出**为 4 大栅格场景唯一首选主路由（`.svg` 走纯矢量 `<text>` 原位编辑），集成低通平滑 + 分场景自适应 64×64 审计、定向返修提示词、可选局部裁切回贴 / 终图 Pillow 微修补刀以及不自毁洁净三文件契约交付。

## 目录结构

- `SKILL.md`：双路由执行手册、平台修图/VLM 工具调用指引、四场景骨架与 64 轮/900 秒节奏。
- `OVERVIEW.md`：安装依赖、目录结构与全量 CLI 命令说明。
- `SUBMISSION.md`：任务定位、能力边界与离线合成样例及对抗探针实测记录。
- `LICENSE.txt`：MIT 许可协议。
- `notes/methodology.md`：四场景分治提示词、双路由策略、64×64 审计与局部补刀算法说明。
- `notes/contracts_recovery.md`：嵌套 `output_contract`、洁净 `/app/output/` 隔离、`--finalize-values` 与故障恢复矩阵。
- `scripts/label_refine_cli.py`：薄 CLI 入口（`inspect` / `plan` / `grid` / `crop` / `composite` / `patch` / `svg-edit` / `audit-only` / `repair-prompt` / `audit`）。
- `lib/probe_and_plan.py`：只读探底（含多路径 `resources.yaml` 与 `task.md`）、零像素框摘要与起步配置、四场景分治提示词编译与定向返修 Prompt 生成。
- `lib/image_audit.py`：`0–1000` 网格叠图、高分局部裁切与羽化回贴、Pillow/标准库 PNG 统一白底读取、`<=5%` 缩放容差、64×64 结构色彩审计、2px 边墨裁切检测、`diff_heatmap.png`、`2×2` 切片、`3× BEFORE|AFTER|DIFF` 对照条与 SVG `<text>` 精准改字。
- `lib/pil_patch.py`：终图外科 Pillow 微修补刀（纯色底自动采样边缘 RGB 去残影/单标签重置，不覆盖既有修改）。
- `lib/contract_io.py`：科学符号安全折叠（严守上下标）、嵌套 `output_contract` 解析、洁净三文件交付、`--text-only` 诚实降级与 `--finalize-values` 原子叠加。
- `sandbox/try_offline.py` & `sandbox/sample_plan.json`：零残留离线全链路演示脚本与光伏样例配置。
- `sandbox/adversarial_probes.py`：6 项离线对抗故障注入探针（用于验证语言锁、术语防误报、宽图回贴、无副作用审计、局部补刀与开放契约护栏，非官方分数）。
- `tests/`：单元测试与故障注入测试套件。

## 安装与依赖

- Python 3.9+（核心链路仅依赖标准库即可运行）。
- 可选增强库：`Pillow`（处理 JPEG/RGBA/索引图/灰度图、双线性缩放与羽化回贴；缺失时回退纯标准库 PNG 编解码器）、`PyYAML`（解析 `resources.yaml`；缺失时使用内置子集解析器）。

## 快速上手

```sh
python3 -B scripts/label_refine_cli.py --help
python3 -B sandbox/try_offline.py
python3 -B sandbox/adversarial_probes.py
python3 -B -m unittest discover -s tests -v
```

> 注：`sandbox/adversarial_probes.py` 为离线合成护栏探针，验证本地脚本容错与契约防线，不代表官方评测分数。

## 命令与退出码表

| 子命令 | 核心作用 | 退出码 `0` | 退出码 `2` |
| --- | --- | --- | --- |
| `inspect` | 只读探测原图与多路径配置，写出 `inspect_digest.md`、`plan.starter.json`、`locked_prompt.txt` | 恒返回 `0`（缺失原图记 `warnings[]`） | — |
| `plan` | 编译四场景语言锁定计划与 `locked_prompt.txt`（零像素框可用，多结构术语表顶部编号全量列出） | 通过限定语与结构校验（漏词记 `warnings[]`） | 空编辑表或删实验限定语 |
| `grid` | 生成 `0–1000` 归一化坐标参考网格图（可选局部补刀） | 成功导出参考图 | 读图失败 |
| `crop` / `composite` | 仅在全图直出仍有 1–2 处顽固局部未过关时导高分裁切并羽化回贴 | 成功导出或无痕回贴 | 坐标或图像不可读 |
| `patch` | 对终图执行纯色底单点去残影或单标签微修（可选补刀） | 成功输出修补终图 | 图像不可读 |
| `svg-edit` | SVG 纯矢量 `<text>` 原位改字/换行/擦除 | 全部目标节点完成 | 源文本未匹配 |
| `audit-only` | 无副作用分场景自适应审计：仅向 `/app/work/` 输出热图、`2×2` 切片与 `3×` 对照条 | 分场景结构与色彩通过 | 毁灭性重绘/越界或超出场景门禁 |
| `repair-prompt` | 仅针对失败项生成定向返修 Prompt（第 1–3 轮） | 成功写入返修 Prompt | — |
| `audit` | 单步不自毁收口（兼容多结构 `--observations`、无 VLM 自动 `allow_text_only`、`--finalize-values`）与洁净 3 文件交付 | 有效成图且契约齐全（`completed`） | 缺/空图、`>5%` 畸变、`grid_corr<0.65` 或缺契约项（`partial`） |
