# `pv-stat-audit` 总览

面向光伏薄膜与光电材料表征数据的证据先行统计分析与解读 Skill 包。采用 `inspect → analyze [--plan] → verify → finalize` 四命令闭环，支持自动探索与确认性计划双模式、4 张原始质量账本、12 类标准统计方法 + 完整诊断 OLS、可编辑 SVG 诊断图、原始表独立重算核验与原子契约终结。

## 目录结构

- `SKILL.md`：核心执行手册、确认性 JSON 骨架与 64 轮 / 900 秒节奏。
- `OVERVIEW.md`：本安装、结构与命令说明。
- `SUBMISSION.md`：任务定位、能力边界与离线合成样例测试记录。
- `LICENSE.txt`：MIT 许可协议。
- `notes/methodology.md`：4 张质量账本、低基数整数检测、12+1 统计方法、稀疏/零方差停估与 SVG 指纹规范。
- `notes/contracts_recovery.md`：多源只读接入、独立重算 `verify` 与 `finalize` 原子字段覆写说明。
- `scripts/stat_audit_cli.py`：薄 CLI 入口（`inspect` / `analyze` / `verify` / `finalize`）。
- `lib/ingest_and_quality.py`：CSV/TSV/JSON/冻结 SQLite 只读加载、4 张原始质量账本、低基数整数编码识别与 AST 安全派生。
- `lib/inference_and_svg.py`：12 类统计方法 + OLS（HC3/残差正态性/Cook's D/RESET-2）、自动探索模式与可编辑 SVG 诊断图。
- `lib/report_verify_finalize.py`：自然语言 + 表格报告、多账本导出、独立重算 `verify` 与原子 `finalize`。
- `sandbox/try_offline.py` & `sandbox/sample_plan.json`：零残留离线全链路演示脚本与光伏样例计划。
- `tests/`：单元测试与故障注入测试套件。

## 安装与依赖

- Python 3.9+（内置纯 Python 矩阵求解、SVG 诊断图与统计近似回退）。
- 可选增强库：`numpy`、`scipy`（提供精确 Shapiro-Wilk、Fisher 精确检验、t/F/χ² 分布与矩阵求解）。

## 快速上手

```sh
python3 -B scripts/stat_audit_cli.py --help
python3 -B sandbox/try_offline.py
python3 -B -m unittest discover -s tests -v
```

## 命令与退出码表

| 子命令 | 核心作用 | 退出码 `0` | 退出码 `2` |
| --- | --- | --- | --- |
| `inspect` | 只读扫描多表结构与低基数整数分组列 | 探测完成 | SQLite 含未合并 WAL 或无可读表 |
| `analyze` | 运行自动探索或确认性统计并产出质量账本、SVG 与报告 | 硬校验全过（`completed`） | 非法派生、把整数编码当连续变量回归或合同缺口 |
| `verify` | 从 `/input` 重算指标并比对 SVG `data-fingerprint` | 指标与图件零漂移 | 发现数值篡改或 SVG 指纹不匹配 |
| `finalize` | 原子覆盖自定义 `output_contract` 顶层字段至 `result.json` | 终检通过（`completed`） | 缺少合同必交顶层字段或文件 |
