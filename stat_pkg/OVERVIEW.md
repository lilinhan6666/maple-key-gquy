# `pv-stat-audit` 总览

面向光伏薄膜与光电材料表征场景的证据先行科研统计分析与结果解读 Skill 包。提供 `inspect → analyze → verify → finalize` 四步闭环，每次运行产出 5 份可核验 CSV 数据表、4 项原始质量台账、13+ 标准与自动统计方法组合、`figures/*.svg` 诊断图及原始输入重算防漂移验证。

## 目录结构

- `SKILL.md`：核心执行手册、13+ 方法组合 JSON 骨架、统计解读红线与 64 轮/900 秒节奏。
- `OVERVIEW.md`：本安装、结构与命令说明。
- `SUBMISSION.md`：任务定位、能力边界与离线合成样例及对抗探针实测记录。
- `LICENSE.txt`：MIT 许可协议。
- `notes/methodology.md`：质量审计、13+ 统计方法、OLS 诊断与 SVG 指纹规范。
- `notes/contracts_recovery.md`：5 份官方表、开放契约 `--finalize-values` 与故障恢复。
- `scripts/stat_audit_cli.py`：薄 CLI 入口（`inspect` / `analyze` / `verify` / `finalize`）。
- `lib/ingest_and_quality.py`：多源表只读接入（CSV/TSV/JSON/冻结 SQLite）、`column_roles` 与类别码分级识别、4 独立质量台账、基于 `cleaned_rows` 的 `deduplicated_rows`、`row_quality.csv`、AST 安全派生（`expr`/`bin`/`ratio`）与 `where`/`filter` 子组筛选。
- `lib/inference_and_svg.py`：`describe`/`auto` + 全连续列探索初筛（≤20 列 + Holm + 核心相关）+ 12 经典统计检验（`paired_t`/`wilcoxon` 省 `id_col` 与零差值兜底）+ `ols`（HC3/Shapiro/Cook's D/RESET-2）与 `figures/*.svg` 可编辑诊断图。
- `lib/report_verify_finalize.py`：单测试异常隔离、表名回退匹配、`case.json` 内嵌计划自动执行、5 表落盘、自然语言报告、`verify` 重算防漂移以及 `contract_valid`/`needs_agent_mapping` 开放契约门禁终结。
- `sandbox/try_offline.py` & `sandbox/sample_plan.json`：零残留离线全链路演示脚本与光伏样例计划。
- `sandbox/adversarial_probes.py`：6 项离线对抗故障注入探针（合成护栏验证，非官方分数）。
- `tests/`：单元测试与故障注入测试套件。

## 安装与依赖

- Python 3.9+（核心全链路支持纯标准库运行）。
- 可选增强库：`numpy`、`scipy`（提供精确 Shapiro-Wilk、Levene、Fisher 精确检验与矩阵求解；缺失时自动切换纯标准库近似算法）。

## 快速上手

```sh
python3 -B scripts/stat_audit_cli.py --help
python3 -B sandbox/try_offline.py
python3 -B sandbox/adversarial_probes.py
python3 -B -m unittest discover -s tests -v
```

> 注：`sandbox/adversarial_probes.py` 为离线合成护栏探针，验证本地脚本防线，不代表官方评测分数。

## 命令与退出码表

| 子命令 | 核心作用 | 退出码 `0` | 退出码 `2` |
| --- | --- | --- | --- |
| `inspect` | 只读画像多源表并输出 `inspect_digest.md`、`plan.starter.json`、`inspect.json` | 恒返回 `0`（缺表记 `warnings[]`） | — |
| `analyze` | 执行探索或确认性统计，输出 5 表、`assumptions.json`、`analysis_evidence.json`、`figures/*.svg` | 全流程与契约通过 | 源不可读、非法派生、整数编码误作连续或缺必交文件 |
| `verify` | 从 `/input` 原始表重算统计量、核查 `cleaned.csv` 缺测未填零与 SVG 指纹 | 全部指标与指纹一致 | 指标漂移、缺测被填零或 SVG 指纹被篡改 |
| `finalize` | `--finalize-values` 原子叠加顶层自定义契约字段并严审开放契约 | 必填文件与字段齐备 | 缺开放契约必填字段或必交文件 |
