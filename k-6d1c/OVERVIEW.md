# `pv-study-flow` 总览

面向光伏薄膜与光电材料表征场景的科研多步骤数据分析 Skill 包。提供只读多源加载、防膨胀联表、逐笔排除账本、AST 安全派生、6 类预设统计推断（主分析 + `1.5×IQR` 敏感性双轨）、图-检验成员同源绑定与不依赖文件哈希的原表重算审计。

## 目录结构

- `SKILL.md`：核心执行手册、多步骤 JSON 骨架与 64 轮 / 900 秒节奏。
- `OVERVIEW.md`：本安装、结构与命令说明。
- `SUBMISSION.md`：任务定位、能力边界与离线合成样例测试记录。
- `LICENSE.txt`：MIT 许可协议。
- `notes/methodology.md`：统计预设、按主键配对、HC3/Cook's D/RESET-2、稀疏表停估与图-检验绑定规范。
- `notes/contracts_recovery.md`：冻结 SQLite 红线、动态 `output_contract`、`allowed_files` 与防篡改审计说明。
- `scripts/study_flow_cli.py`：薄 CLI 入口（`scan` / `run` / `audit`）。
- `lib/ingest_clean.py`：多编码 CSV/TSV、冻结只读 SQLite（WAL 拦截 + authorizer）、双源镜像核对、防 m:m 膨胀联表、排除账本与 AST 安全派生。
- `lib/stats_engine.py`：`describe`、`group_compare`（+ Holm 事后）、`paired_compare`、`correlation`（+ Fisher-z CI）、`ols`（+ HC3/Cook's D/RESET-2）、`categorical`（+ OR/RD/稀疏停估）与 1.5×IQR 敏感性双轨。
- `lib/plots_report_audit.py`：成员同源绘图、单源回填 Markdown 报告、`reproduce.py` 与独立重算 `audit`。
- `sandbox/try_offline.py` & `sandbox/sample_study.json`：零残留离线全链路演示脚本与光伏样例配置。
- `tests/`：单元测试与故障注入测试套件。

## 安装与依赖

- Python 3.9+（核心数据清洗、冻结 SQLite、统计引擎与独立重算审计均含纯标准库回退）。
- 可选增强库：`numpy`、`scipy`（精确分布函数与矩阵运算，缺失时自动回退内置数值实现）、`matplotlib`（生成成员同源 PNG 图件，缺失且合同未强求 PNG 时仅记录 `warnings[]`）。

## 快速上手

```sh
python3 -B scripts/study_flow_cli.py --help
python3 -B sandbox/try_offline.py
python3 -B -m unittest discover -s tests -v
```

## 命令与退出码表

| 子命令 | 核心作用 | 退出码 `0` | 退出码 `2` |
| --- | --- | --- | --- |
| `scan` | 只读扫描 CSV/TSV 编码与冻结 SQLite 表结构 | 探测完成并写入 `scan.json` | SQLite 含未合并 WAL 或文件损坏 |
| `run` | 执行清洗、统计双轨、成员同源绘图与单源报告交付 | 全部硬校验通过（`completed`） | 联表膨胀、非法派生、零有效样本或契约缺口 |
| `audit` | 直接从 `/input` 原始数据重算并核验报告/图表/指标 | 所有指标、CI 半宽、分母与图-检验成员一致 | 发现任何篡改、半宽错误、分母不符或图-检验脱节 |
