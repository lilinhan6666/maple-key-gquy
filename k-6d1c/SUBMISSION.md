# `pv-study-flow` 作品说明

## 一、好任务

光伏薄膜与光电材料表征研究（如钙钛矿器件不同退火温区 `300 K`/`350 K`/`380 K` 的 `PCE (%)`、`Voc (V)`、`Jsc (mA/cm²)`、`FF (%)` 对比、退火前后配对追踪以及封装器件 `T80` 良率分析）常同时涉及多编码实验台账（UTF-8/UTF-16/GB18030 CSV/TSV）与冻结 SQLite 实验数据库快照，需要串联“只读清洗 → 联表派生 → 多类统计推断 → 敏感性对照 → 图表与报告交付 → 独立复算审计”完整链路。

实务中最易导致结论失真的高危陷阱集中在五点：（1）把 CSV 导出表与 SQLite 镜像表误拼接导致样本量 `n` 静默翻倍，或对未合并 `-wal` 的冻结数据库静默读到旧数据；（2）多对多联表造成样本量膨胀，或把前导零编号（`007`）转整数、把真零漏电流 `0` 误判成缺失值；（3）配对检验误按行号对齐，或在存在落单未配对器件时未区分“完整配对均值差”与“两时点边缘均值差”；（4）推断图绘制的样本集合与对应统计检验实际纳入成员脱节；（5）手工抄数或二次润色报告导致 p 值、分母或置信区间半宽漂移。

## 二、好作品与已知边界

`pv-study-flow` 采用极薄 CLI（`scripts/study_flow_cli.py`：`scan → run → audit`）与三模块高内聚库分层架构：

1. **多源只读接入与清洗账本（`lib/ingest_clean.py`）**：自动解码 UTF-16/UTF-8-SIG/UTF-8/GB18030 分隔表；SQLite 接入先拦截非空 `-wal` 文件（`unmerged_wal_detected`），再以 `mode=ro&immutable=1` + `PRAGMA query_only=ON` + `set_authorizer` 白名单锁死只读，支持 `SELECT`/`WITH` 查询；双源镜像仅做主键与逐格核对绝不拼接；联表前检查基数拦截 `m:m` 膨胀（`join_row_inflation`）；保留前导零 ID 与真零 `0.0`，歧义日期（如 `03/04/2026`）原样保留并记入软告警，所有排除记录写入逐笔账本 `exclusions.json`；`derive` 派生列采用 `ast.parse(..., mode="eval")` 白名单静态校验，拦截任意代码注入。
2. **六类标准统计引擎与 1.5×IQR 敏感性双轨（`lib/stats_engine.py`）**：完整实现 `describe`、`group_compare`（`welch_t`/`student_t`/`mann_whitney`/`anova`/`welch_anova`/`kruskal` + Holm-Bonferroni 事后）、`paired_compare`（`paired_t`/`wilcoxon`，严格按主键 `id_col` 配对并分别列出完整配对差与两时点边缘均值差）、`correlation`（`pearson`/`spearman` + Fisher-z 95% CI）、`ols`（经典 SE + HC3 稳健 SE + Cook's D `> 4/n` 自动剔除重拟合 + Ramsey RESET-2 设定检验）以及 `categorical`（`fisher`/`chi_square` + 2×2 OR/RD + 稀疏零格安全停估）；所有检验均落盘 `included_keys` 并自动执行主分析（留极值）vs `1.5×IQR` 敏感性双轨对比。
3. **成员同源绘图、单源回填报告与防篡改审计（`lib/plots_report_audit.py`）**：推断图强制绑定 `analysis_id`，仅绘制对应检验的 `included_keys` 并落盘 `plots_manifest.json`；自然语言 + Markdown 表格报告 `report.md` 由 `metrics.json` 单源回填，零原始 Python `dict` 倾倒，并附可独立复跑的 `reproduce.py`；独立 `audit` 即使开启 `--no-hash-check` 仍直接回读 `/input` 原始表从零重算，精准拦截篡改 p 值、错误 CI 半宽、分母不匹配与图-检验成员脱节。

**已知边界**：（1）`ols` 要求设计矩阵满秩且 `n > p + 1`，完全共线性将显式报错；（2）缺失 `scipy` 时自动回退内置正态/Cornish-Fisher 尾概率近似，缺失 `matplotlib` 且合同未要求 PNG 时仅记入软告警而不阻断数值交付。

## 三、好效果

> **声明**：以上及下表全部为离线自建光伏合成样例与故障注入的实测结果，非官方隐藏案分。

在本地 Python 3.14 离线环境下，对 `pv-study-flow` 执行 `--help`、零残留沙盒演示 `sandbox/try_offline.py` 与 `tests/` 全部 10 项单元及故障注入测试，结果 **10/10 全通过（0 失败、0 跳过）**；沙盒演示跑通 22 条原始光伏记录（含 CSV + 冻结 SQLite 双源镜像、前导零批次号 `001`、真零 `leak_ma=0`、1 条缺失排除、2 条未配对器件与 1 条 `33.5%` 极值）的 `scan → run → audit --no-hash-check` 全链路，输出 `completed` 且包内 0 文件残留。

| 离线合成测试 / 故障注入用例 | 对应模块与机制 | 实测观测结果 | 判定 |
| --- | --- | --- | --- |
| UTF-16 / UTF-8-BOM / GB18030 多编码接入 | `load_delimited_table` | 3 种编码全无损解析，保留前导零 `"007"` 与中文备注 | 通过 |
| 冻结 SQLite `WITH` 只读 + 写/DDL/未合并 WAL 注入 | `open_frozen_sqlite` | `WITH` 通过；`INSERT`/`DROP` 授权拒绝；非空 `-wal` 报 `unmerged_wal_detected` | 通过/拦截 |
| 双源镜像核对 + `m:m` 联表膨胀 + 不安全 AST 注入 | `ingest_clean.py` | 镜像不翻倍 `n` 检出 1 格差；`m:m` 拦截膨胀；4 类非法表达式全拦截 | 通过/拦截 |
| 乱序长表按主键配对 + 配对差 vs 边缘差分离 | `run_paired_compare` | 完整配对 `n=3` 均值差 `3.5`，边缘差 `7.625`，精准剔除落单 `PV-004`/`PV-005` | 通过 |
| 6 类预设（含 Holm / Fisher-z / HC3 / Cook's D / RESET-2） | `stats_engine.py` | 全部 6 预设精确运行，`PV-016` 触发 Cook's D 重拟合与 `1.5×IQR` 敏感性移除 | 通过 |
| 2×2 稀疏零频格分类检验安全停估 | `run_categorical` | 置 `estimation_stopped=true`、`odds_ratio=null`，零 `NaN`/`Inf` | 拦截 |
| 无哈希 `--no-hash-check` 审计四重篡改注入 | `audit_outputs_against_raw` | 同步拦截分母篡改、p 值篡改、CI 半宽错误与配对图混入落单 `PV-008`，退出码 `2` | 拦截 |
| `allowed_files` 白名单隔离 + 软告警不降级 | `study_flow_cli.py run` | 含软越界与歧义日期仍输出 `completed`；白名单外 `reproduce.py`/图件留 `work` | 通过 |
