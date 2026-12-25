# `pv-stat-audit` 作品说明

## 一、好任务

科研数据分析（如钙钛矿薄膜不同退火温区效率对比、工艺批次编码差异检验、器件老化前后配对变化以及 `Voc`/`Jsc` 对 `PCE (%)` 的多元回归建模）中，最易导致结论失真甚至学术不端的五类风险是：（1）在清洗前未留存原始快照，或直接把缺测单元格填成 `0` 扭曲均值与方差；（2）把整数编码分组列（如工艺配方码或 Wine 类别 `1/2/3`）误作连续数值投入线性回归；（3）遇到多问题组合任务时拆散分析、漏掉 `r×c` 列联表 Cramér's V 或未提供假设前提与 Holm 多重校正；（4）凭记忆复述经典公开数据集数字而非针对 `/input` 原始表实算；（5）报告、诊断图与原始表脱节，篡改 p 值或图件数据后无独立复算防线。

## 二、好作品与已知边界

`pv-stat-audit` 采用 `scripts/stat_audit_cli.py`（薄 CLI）+ `lib/`（3 个高内聚业务模块）构建证据先行四步闭环（`inspect → analyze → verify → finalize`）：

1. **只读探底与五份可核验表（`lib/ingest_and_quality.py` + `lib/report_verify_finalize.py`）**：`inspect` 恒返回 `exit 0`，只读探测多源 CSV/TSV/JSON 与冻结 SQLite（`mode=ro&immutable=1` + `PRAGMA query_only=ON` + 白名单授权，仅放行 `SELECT`/`WITH`/白名单 `PRAGMA` 且拦截未合并 WAL），自动产出 `inspect_digest.md` 与 `plan.starter.json`。每次 `analyze` 必出 5 份可核验数据表：`raw_snapshot.csv`、`cleaned.csv`（缺测与非法数字串严格留空 `""`，绝不填 `0`，实测真零原样保留）、`row_quality.csv`（涵盖缺失、非法数字串、精确重复组、Tukey `1.5×IQR` + Modified-Z 离群点四独立台账，并同步落盘 4 张明细表）、`descriptives.csv`、`posthoc.csv`（`k>=3` Holm 校正），支持通过 `column_roles` 显式锁定整数编码分组列。
2. **13+ 多问自由组合统计引擎与可编辑诊断图（`lib/inference_and_svg.py`）**：无 `--plan` 时透明披露 `auto_exploratory` 探索初筛；带 `--plan` 时可在单计划内自由组合 `describe`、`auto`（基于正态性与 Levene 方差齐性自动择法）、`welch_t`、`student_t`、`mann_whitney`、`anova`、`welch_anova`、`kruskal`、`paired_t`、`wilcoxon`、`pearson`、`spearman`、`chi_square`（支持任意 `r×c` 列联表 + Cramér's V，2×2 附 OR/RD）、`fisher` 与 `ols`（单/多元、HC3 稳健 SE/CI、残差正态性、Cook's D `> 4/n` 重拟合、Ramsey RESET-2）。零方差或稀疏表诚实停估；精确重复默认保留并自动附去重敏感性对比；同步生成带 16 位 `data-fingerprint` 的可编辑 `figures/*.svg`、`assumptions.json` 与 `analysis_evidence.json`。
3. **原始重算核验与开放契约原子收口**：`verify` 直接从 `/input` 原始表重算全部统计量、检查 `cleaned.csv` 缺测是否被误填零以及 `figures/*.svg` 数据指纹；`finalize` 与 `analyze` 支持 `--finalize-values` 将任意顶层自定义契约字段（数字/列表/对象/文本）原子叠加至 `result.json` 且支持同一 `/app/output/` 安全覆写重跑，绝不静默跳过未提供必填字段。

**已知边界**：（1）当前回归模块聚焦线性 OLS 与 HC3 稳健推断，暂不涵盖分层混合效应模型或生存分析；（2）缺失 `scipy` 时部分检验（如 Shapiro、Fisher 精确检验）回退至标准库近似算法。

## 三、好效果

> **声明**：以上及下表全部为离线自建光伏合成样例与护栏对抗探针的实测结果，非官方隐藏案分。

在 Python 3.14 离线环境下依次运行 `python3 -B sandbox/try_offline.py`、`python3 -B sandbox/adversarial_probes.py`（离线合成护栏探针，非官方分数）与 `python3 -B -m unittest discover -s tests -v`，结果 **6/6 单元测试全通过（0 失败、0 跳过）**、**6/6 对抗探针全通过**，沙盒全链路（`inspect` → `auto_exploratory` → 确认性 5 表 + `figures/*.svg` → `verify` → `finalize`）退出码 `0`、包内 0 残留。

| 离线合成测试 / 对抗探针 | 对应机制 | 实测观测结果 | 判定 |
| --- | --- | --- | --- |
| 缺测留空不填零 + 伪造填零拦截（探针 1） | `cleaned.csv` + `verify` | 实测 `0.0` 保留、缺测留空；篡改填 `0` 触发 `missing_imputed_in_cleaned` | 通过/拦截 |
| SQLite 写操作/危险 PRAGMA 拦截（探针 2） | `_ro_authorizer` | 放行 `PRAGMA table_info`；拦截 `DELETE`/`INSERT`/`writable_schema` | 通过/拦截 |
| 整数编码 `1/2/3` 禁回归 + `auto` + `3×3`（探针 3） | `column_roles` + `chi_square` | 拦截 `wine_class` 进 OLS；`auto` 择法正确，`3×3` 输出 Cramér's V | 拦截/通过 |
| 篡改 `p_value` 与 `figures/*.svg` 指纹（探针 4） | `verify_analysis_against_raw` | `exit 2` 同时捕获 `metric_drift` 与 `svg_fingerprint_mismatch` | 拦截 |
| 零方差与退化稀疏表诚实停估（探针 5） | `run_confirmatory_test` | 返回 `estimation_stopped=True` 且无 `NaN`/`Infinity` | 通过 |
| 开放契约 `--finalize-values` 覆写重跑（探针 6） | `finalize_result_contract` | 缺自定义字段 `exit 2`；补齐后原子覆写返回 `completed` | 拦截/通过 |
| 全量 13+ 方法、OLS 诊断与 5 表验证单测 | `tests/` 6 项套件 | 覆盖全部 13+ 方法、4 质量台账、去重敏感性与防篡改校验 | 6/6 通过 |
