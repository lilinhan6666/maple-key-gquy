# `pv-paper-deck` 总览

面向光伏薄膜与光电材料论文的证据先行学术 PPT 生成 Skill 包，采用 `ingest → profile → build → render-audit` 四阶段闭环，实现逐页原文证据绑定、AST 派生指标验真、240-DPI 同栏裁图、原生三线表、负值安全柱图、4 段互补讲稿与母版双字节 SHA-256 锁定。

## 目录结构

- `SKILL.md`：核心执行手册、证据与指标 JSON 骨架与 64 轮 / 900 秒节奏。
- `OVERVIEW.md`：本安装、结构与命令说明。
- `SUBMISSION.md`：任务定位、能力边界与离线合成样例测试记录。
- `LICENSE.txt`：MIT 许可协议。
- `notes/methodology.md`：证据溯源、AST 计算指标、负值柱图 XML、240-DPI 同栏裁图与 4 段讲稿规范。
- `notes/contracts_recovery.md`：精确页数读取、母版 SHA-256 锁定、LibreOffice 实投降级与逐字节回退机制。
- `scripts/paper_deck_cli.py`：薄 CLI 入口（`ingest` / `profile` / `build` / `render-audit`）。
- `lib/ingest_and_profile.py`：PDF/文本按页索引、240-DPI 旋转页同栏裁图、`.pptx`/`.potx` 模板画像与母版锁。
- `lib/deck_builder.py`：证据与 AST `computed_metrics` 校验、原生三线表/负值安全柱图/KPI 卡、双字体与 4 段讲稿构建。
- `lib/render_and_audit.py`：OOXML 不变量审计、LibreOffice + PyMuPDF 实投渲染、改坏逐字节回退与动态契约交付。
- `sandbox/try_offline.py` & `sandbox/sample_deck_plan.json`：零残留离线全链路演示脚本与光伏样例计划。
- `tests/`：单元测试与故障注入测试套件。

## 安装与依赖

- Python 3.9+；可选增强库：`python-pptx`、`pymupdf`（包裹于 `contextlib.redirect_stdout(sys.stderr)`）、系统 `soffice`/`libreoffice`（缺失时诚实保留可编辑 PPTX 与结构校验，不伪造 PDF）。

## 快速上手

```sh
python3 -B scripts/paper_deck_cli.py --help
python3 -B sandbox/try_offline.py
python3 -B -m unittest discover -s tests -v
```

## 命令与退出码表

| 子命令 | 核心作用 | 退出码 `0` | 退出码 `2` |
| --- | --- | --- | --- |
| `ingest` | 按物理页索引论文并解析精确页数/时长约束 | 索引完成 | 缺失论文、加密 PDF 或无文字层扫描件 |
| `profile` | 画像 `.pptx`/`.potx` 模板或 `starting_deck` 并锁定母版 SHA-256 | 画像完成 | 模板损坏 |
| `build` | 核验原文引文与 AST 指标，生成原生 PPTX 与讲稿 | 构建且证据全过 | 页数不符、引文失实、计算错误或封面含 `case_id` |
| `render-audit` | 审计母版哈希/零 AutoFit，实投渲染并在退化时逐字节回退 | 全部硬审计通过（`completed`） | 母版篡改、AutoFit 违例或空白页（`partial`） |
