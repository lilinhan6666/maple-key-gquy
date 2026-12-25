# `pv-stat-audit` 作品说明

## 一、好任务

科研数据分析（如光伏薄膜退火温区效率对比、工艺批次编码差异检验、器件老化前后配对变化以及多因素回归建模）中，最易导致结论失真或流程失分的五类问题是：（1）未保留原始快照或把缺测单元格填成 `0` 扭曲统计量；（2）把显式分类码（如 Wine 类别 `1/2/3`、工艺配方码）误当连续数值回归，或反过来将低基数整数实验量（如龄期 `7/14/28/56` 天、温度/剂量）误杀导致整次分析崩溃；（3）无计划探索时只筛查单列导致多特征表信息严重残缺，或单条测试异常拖垮其余统计与 5 表落盘；（4）凭记忆背诵公开数据集数值而非对 `/input` 原始表实算；（5）开放契约缺少 `contract_valid` / `needs_agent_mapping` 门禁，导致未完成顶层自定义字段映射即提前结束。

## 二、好作品与已知边界

`pv-stat-audit` 采用 `scripts/stat_audit_cli.py`（薄 CLI）+ `lib/`（3 个高内聚模块）构建证据先行四步闭环（`inspect → analyze → verify → finalize`）：

1. **只读探底、五份可核验表与分级列角色（`lib/ingest_and_quality.py`）**：`inspect` 恒返回 `exit 0`，只读探测多源 CSV/TSV/JSON 与冻结 SQLite（`mode=ro&immutable=1` + `PRAGMA query_only=ON` + 白名单授权，拦截写操作与未合并 WAL），写出 `inspect_digest.md` 与 `plan.starter.json`。每次 `analyze` 落盘 5 份可核验 CSV（`raw_snapshot.csv`、`cleaned.csv` 缺测严格留空不填零、`row_quality.csv`、`descriptives.csv`、`posthoc.csv`）与 4 张明细质量台账；`deduplicated_rows` 基于已清洗 `cleaned_rows` 构造；仅对显式声明分类/标识角色或明显类别码列名（`class`/`group`/`code`/`species` 等）硬拦截回归，对低基数整数实验数值列正常计算并记 `low_cardinality_integer_predictor_advisory`。
2. **全列探索、多派生语法与单测试容错隔离（`lib/inference_and_svg.py` + `lib/report_verify_finalize.py`）**：无 `--plan` 时优先编译执行 `case.json` 内嵌 `analysis_plan`/`derive`/`tests`；真正无计划进入 `auto_exploratory` 时对最多前 20 个连续列全量做 `auto` 组间检验与 Holm 校正，并补充核心连续变量对相关初筛；支持 `expr`/`bin`/`ratio` 派生与 `where`/`filter` 子组筛选；`paired_t`/`wilcoxon` 支持省略 `id_col` 按行号配对且安全捕获全零差值异常；`table` 名自动去扩展名/唯一表回退；单条测试出错仅隔离为 `estimation_stopped: true`，绝不阻断其余检验与 5 表/`report.md` 产出。
3. **开放契约 `contract_valid` 门禁与原始重算核验**：`deliver_analysis_outputs` 无论是否传 `--finalize-values` 均解析嵌套与列表式 `output_contract`，凡有未映射必填顶层字段必在 `result.json` 诚实写出 `contract_valid: false` 与 `needs_agent_mapping: [...]` 防止早停；`verify` 直接从 `/input` 重算统计量、缺测留空与 `figures/*.svg` 数据指纹；`finalize --finalize-values` 原子叠加自定义字段并校验通过。

**已知边界**：（1）当前回归聚焦线性 OLS 与 HC3 稳健推断，暂不含分层混合效应或生存分析；（2）缺失 `scipy` 时部分检验回退至标准库近似。

## 三、好效果

> **声明**：以上及下表全部为离线自建合成样例与护栏对抗探针的实测结果，非官方隐藏案分。

在 Python 3.14 离线环境下依次运行 `python3 -B -m unittest discover -s tests -v`、`python3 -B sandbox/adversarial_probes.py`（离线合成护栏探针，非官方分数）与 `python3 -B sandbox/try_offline.py`，结果 **10/10 单元测试全通过（0 失败、0 跳过）**、**6/6 对抗探针全通过**，沙盒全链路退出码 `0`、包内 0 残留。

| 离线合成测试 / 对抗探针 | 对应机制 | 实测观测结果 | 判定 |
| --- | --- | --- | --- |
| 开放契约未传 `--finalize-values` 门禁（新单测 1） | `_parse_output_contract` + `deliver_analysis_outputs` | 诚实写出 `contract_valid=False` 与 `needs_agent_mapping`；`finalize` 后翻为 `True` | 通过 |
| `age=[7,14,28,56]` 放行记 advisory + `class` 拦截（新单测 2） | `_check_continuous_predictors` + 单测试隔离 | `age` 正常跑 `ols` 附 advisory；显式 `class` 拦截且不炸毁 5 表 | 通过/拦截 |
| 5 连续列 `auto_exploratory` 全量筛查 + Holm（新单测 3） | `run_auto_exploratory` | 5 列全筛查并附核心相关与 `p_holm_family` 校正 | 通过 |
| 省 `id_col` 配对 + `bin`/`ratio` 派生 + `where`（新单测 4） | `apply_ast_derivations` + `run_confirmatory_test` | 无 `id_col` `paired_t`、零差 `wilcoxon`、`age_bin` 与表名回退均通过 | 通过 |
| 6 项离线护栏对抗探针（缺测/SQLite/整数码/防篡改/停估/契约） | `sandbox/adversarial_probes.py` | 6/6 全通，全部原始重算与开放契约防线完整保留 | 6/6 通过 |
| 全量 10 项单测与离线全链路演示 | `tests/` + `sandbox/try_offline.py` | 5 表、4 台账、`figures/*.svg`、`verify` 与 `finalize` 全部通过 | 10/10 通过 |
