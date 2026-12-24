# `pv-template-adapt` 总览

面向光伏薄膜与光电材料汇报稿的源绑定双模式学术 PPT 模板适配 Skill 包，采用 `prepare → build → review` 三阶段闭环，支持 Mode A（起始稿迁移至目标模板）与 Mode B（论文/材料 7 类原生组件直迁），内置 2D 装饰区避让、WCAG `>= 4.5:1` 自适应对比度、图片比例误差 `<= 2%`、干净页不误缩与有界 `4×1pt` 防溢出微调。

## 目录结构

- `SKILL.md`：核心执行手册、Mode B JSON 骨架与 64 轮 / 900 秒节奏。
- `OVERVIEW.md`：本安装、结构与命令说明。
- `SUBMISSION.md`：任务定位、能力边界与离线合成样例测试记录。
- `LICENSE.txt`：MIT 许可协议。
- `notes/methodology.md`：Mode A/B 适配、7 类组件、2D 装饰避让、WCAG 对比度、防三处复读与 `4×1pt` 微调规范。
- `notes/contracts_recovery.md`：母版双字节锁、保留页媒体哈希、`review` 独立 PDF 一致性核验与回退策略。
- `scripts/template_adapt_cli.py`：薄 CLI 入口（`prepare` / `build` / `review`）。
- `lib/template_geometry.py`：纯正则 `%XX` 解码、WCAG `>=4.5:1` 计算、2D 矩形避让、`4:3↔16:9` 缩放、300-DPI 裁图与模板画像。
- `lib/dual_mode_builder.py`：Mode A 迁移引擎、Mode B 7 类原生组件构建器、防三处复读、科学溯源校验与有界 `4×1pt` 微调。
- `lib/review_and_deliver.py`：独立 `review`（母版/媒体哈希 + LibreOffice PDF 页数/文本一致性）、逐字节回退、`reproduce.py` 与动态契约交付。
- `sandbox/try_offline.py` & `sandbox/sample_plan_mode_b.json`：零残留离线双模式全链路演示脚本与光伏样例计划。
- `tests/`：单元测试与故障注入测试套件。

## 安装与依赖

- Python 3.9+；可选增强库：`python-pptx`、`Pillow`、`pymupdf`（包裹于 `redirect_stdout(sys.stderr)`）、系统 `soffice`（缺失时诚实保留可编辑 PPTX 不伪造 PDF）。

## 快速上手

```sh
python3 -B scripts/template_adapt_cli.py --help
python3 -B sandbox/try_offline.py
python3 -B -m unittest discover -s tests -v
```

## 命令与退出码表

| 子命令 | 核心作用 | 退出码 `0` | 退出码 `2` |
| --- | --- | --- | --- |
| `prepare` | 画像目标模板深浅底、装饰保护区与母版 SHA-256 并索引源文 | 画像完成 | 缺失模板 |
| `build` | 执行 Mode A 迁移或 Mode B 7 类组件原生构建与溯源校验 | 构建且溯源通过 | 未溯源科学数字、三处复读或封面含 `case_id` |
| `review` | 独立复核母版/媒体哈希、WCAG/AR 与导出 PDF 一致性并交付 | 全部硬审计通过（`completed`） | 任一硬审计失败并触发逐字节回退（`partial`） |
