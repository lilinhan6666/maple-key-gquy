---
name: pv-stat-audit
description: 证据先行科研统计分析与结果解读：5份可核验数据表（缺测留空不填零）、13+标准与自动统计方法自由组合、column_roles整数编码分组保护、可编辑figures/*.svg诊断图、原始重算核验与开放契约原子终结。
---

# `pv-stat-audit` · 统计分析与结果解读

证据先行 4 命令闭环（`inspect → analyze [--plan] → verify → finalize`）：只读接入多表 CSV/TSV/JSON 与冻结 SQLite（`mode=ro&immutable=1` + `PRAGMA query_only=ON` + 白名单授权 + `SELECT`/`WITH`/白名单 `PRAGMA`）。每次运行必出 5 份可核验表（`raw_snapshot.csv`、`cleaned.csv`、`row_quality.csv`、`descriptives.csv`、`posthoc.csv`）及 `assumptions.json`、`analysis_evidence.json`、`figures/*.svg`，并用 `verify` 从 `/input` 原始表独立重算防漂移。

## 一、四步工作流（64 轮 / 900 秒预算分配）

| 阶段 | 目标 | 预算 | 关键产物 |
| --- | --- | --- | --- |
| 1. `inspect` | 只读扫描多源表结构、列角色与低基数整数编码分组列（恒 `exit 0`） | 1–5 轮 / ≤60s | `/app/work/inspect_digest.md`, `plan.starter.json`, `inspect.json` |
| 2. `analyze` | 无 `--plan` 跑披露式 `auto_exploratory`；带 `--plan` 跑 `column_roles` + AST 派生 + 多问组合统计 | 6–38 轮 / ≤480s | `raw_snapshot.csv`, `cleaned.csv`, `row_quality.csv`, `descriptives.csv`, `posthoc.csv`, `assumptions.json`, `analysis_evidence.json`, `figures/*.svg`, `report.md`, `result.json` |
| 3. `verify` | 从 `/input` 原始文件重算统计量、核对 `cleaned.csv` 未把缺测填零与 SVG `data-fingerprint` | 39–52 轮 / ≤220s | `/app/work/verify_report.json` |
| 4. `finalize` | `--finalize-values` 原子叠加自定义顶层契约字段（数字/列表/对象/文本）并严审开放契约 | 53–58 轮 / ≤80s | `/app/output/result.json` |

## 二、标准命令块

```sh
PKG=/skills/weekly-skill
[ -d "$PKG/scripts" ] || PKG=.
python3 -B "$PKG/scripts/stat_audit_cli.py" inspect --input-dir /input --work-dir /app/work
python3 -B "$PKG/scripts/stat_audit_cli.py" analyze --input-dir /input --work-dir /app/work --output-dir /app/output --plan /app/work/plan.json
python3 -B "$PKG/scripts/stat_audit_cli.py" verify --input-dir /input --work-dir /app/work --output-dir /app/output --plan /app/work/plan.json
python3 -B "$PKG/scripts/stat_audit_cli.py" finalize --input-dir /input --output-dir /app/output --finalize-values /app/work/contract_values.json
```

无 `--plan` 时自动进入透明披露的探索性初筛模式（`mode: "auto_exploratory"`，对所有表产出 5 份证据表、描述统计与初筛）：

```sh
PKG=/skills/weekly-skill
[ -d "$PKG/scripts" ] || PKG=.
python3 -B "$PKG/scripts/stat_audit_cli.py" analyze --input-dir /input --work-dir /app/work --output-dir /app/output
```

支持在同一 `/app/output/` 上安全覆写重跑，也可在 `analyze` 直接附带 `--finalize-values /app/work/contract_values.json` 一步收口。

## 三、最小 JSON 配置骨架（单计划多问自由组合 `/app/work/plan.json`）

```json
{
  "sources": {
    "pv": {"path": "pv_devices.csv"},
    "meta": {"path": "pv_meta.sqlite", "query": "WITH b AS (SELECT * FROM batch_info) SELECT * FROM b"}
  },
  "column_roles": {
    "recipe_code": "categorical",
    "device_id": "identifier"
  },
  "derive": [
    {"table": "pv", "name": "pce_gain", "expr": "pce_post - pce_pre"}
  ],
  "tests": [
    {"id": "q1_desc", "table": "pv", "method": "describe", "value_col": "pce_post", "group_col": "anneal_group", "unit": "%"},
    {"id": "q2_auto", "table": "pv", "method": "auto", "value_col": "pce_post", "group_col": "anneal_group", "unit": "%"},
    {"id": "q3_kruskal", "table": "pv", "method": "kruskal", "value_col": "pce_post", "group_col": "recipe_code", "unit": "%"},
    {"id": "q4_pair", "table": "pv", "method": "paired_t", "id_col": "device_id", "pre_col": "pce_pre", "post_col": "pce_post", "unit": "%"},
    {"id": "q5_corr", "table": "pv", "method": "spearman", "x": "voc", "y": "pce_post"},
    {"id": "q6_rxc", "table": "pv", "method": "chi_square", "row_col": "anneal_group", "col_col": "pass_t80"},
    {"id": "q7_ols", "table": "pv", "method": "ols", "id_col": "device_id", "y": "pce_post", "x": ["voc", "jsc"], "unit": "%/unit"}
  ]
}
```

开放契约顶层字段叠加文件 `/app/work/contract_values.json` 示例（支持数字、列表、嵌套对象与文本）：

```json
{
  "headline_method": "welch_t+ols_hc3",
  "significant_questions": ["q2_auto", "q3_kruskal", "q4_pair"],
  "primary_delta_pce": 4.72
}
```

## 四、5 份可核验数据表与 13+ 方法参数矩阵

- **每次运行必出 5 份可核验 CSV + 证据与诊断图**：
  1. `raw_snapshot.csv`：原始输入主表原样快照；
  2. `cleaned.csv`：清洗工作表（**缺测与非法数值串严格留空 `""`，绝不填 `0`**，实测真零 `0`/`0.0` 原样保留）；
  3. `row_quality.csv`：逐行汇总缺失、非法数值字符串、精确重复组与 Tukey `1.5×IQR` + Modified-Z（`> 3.5`）离群点 4 类独立台账（同步写出 4 张明细 `quality_*.csv`）；
  4. `descriptives.csv`：全部连续指标的 `n`、均值、SD、中位数、Q1/Q3/IQR、极值；
  5. `posthoc.csv`：`k >= 3` 多组检验的 Holm 校正两两对照；
  6. 附 `assumptions.json`、`analysis_evidence.json`、`figures/*.svg`（16 位 `data-fingerprint`）与 `reproduce.py`。

| 方法 (`method`) | 必填字段 | 自动输出的核心证据 |
| --- | --- | --- |
| `describe` / `auto` | `value_col` (+ `group_col`) | 总体与分组均值/SD/中位数/IQR/95% CI；`auto` 依正态性与 Levene 自动择法并记录依据 |
| `welch_t` / `student_t` / `mann_whitney` | `value_col`, `group_col` | 原单位组间差/Hodges-Lehmann 与 95% CI、Hedges' g / rank-biserial r、方向 |
| `anova` / `welch_anova` / `kruskal` | `value_col`, `group_col` | 整体 F/H、效应量（$\eta^2$/$\omega^2$/$\varepsilon^2$）与 `posthoc.csv` Holm 事后表 |
| `paired_t` / `wilcoxon` | `id_col`, `pre_col`, `post_col` | 按受试者/器件主键配对的差值均值、95% CI、Cohen's $d_z$ 与差值正态性 |
| `pearson` / `spearman` | `x`, `y` | 相关系数 $r$/$\rho$、Fisher-z 95% CI、$R^2$ 与双变量正态性 |
| `chi_square` / `fisher` | `row_col`, `col_col` | 支持任意 `r×c` 列联表 + Cramér's V；2×2 附 OR/RD 及 CI；稀疏期望 `<1` 诚实停估 |
| `ols` | `y`, `x` (单或列表) | 系数、经典与 HC3 稳健 SE/CI、残差正态性、Cook's D `> 4/n` 重拟合、Ramsey RESET-2 |

## 五、统计解读红线（绝对禁令）

1. **严禁使用记忆中的公开数据集数值**：无论输入文件是否类似经典公开数据集（如 Wine `1/2/3`、Iris、Palmer Penguins、UCI 基准表或光伏文献表），**每一个样本量、均值、标准差、统计量、p 值、效应量与置信区间都必须 100% 来自脚本对 `/input` 原始文件的实算输出**，严禁凭记忆背诵、补全或覆盖任何数值。
2. **严禁把整数编码分组当连续数值**：凡 `1/2/3` 类工艺码、批次码或类别码（如 Wine 类别 `1/2/3`、退火配方码），必须通过 `column_roles` 或自动低基数侦测锁定为 `categorical`，禁止直接做连续线性回归或 Pearson/Spearman 相关。
3. **严禁把缺测填零或静默删除重复**：缺失与非法数字串在 `cleaned.csv` 中留空，实测真零 `0` 不得误判缺失；精确重复默认保留并在 `analysis_evidence.json` 与 `report.md` 同时列出含重复 vs 去重敏感性结果。
4. **严禁过度因果、零假设谬误与黑箱省略**：观察性相关/回归不得声称因果机制；`p >= 0.05` 仅表述“当前样本未检出显著差异”，绝不可断言“两组完全相等”；每条核心结论必须同时给出原单位点估计、95% CI、效应量与方向、多重校正 p 值以及未验证前提与局限。
5. **严禁伪造显著性或跳过停估项**：零方差组、稀疏退化列联表或样本量不足时必须如实报告 `estimation_stopped: true`，绝不输出 `NaN`/`Infinity` 或目测补填 p 值。

## 六、故障与降级对照表

| 故障现象 | 判定类型 | 恢复动作 |
| --- | --- | --- |
| `low_cardinality_integer_group_used_as_continuous` | 硬失败 (`exit 2`) | 在 `column_roles` 标明分类并改用 `anova`/`kruskal`/`auto` |
| `missing_imputed_in_cleaned` / `metric_drift` / `svg_fingerprint_mismatch` | 硬失败 (`exit 2`) | 重跑 `analyze` 从 `/input` 单源重新生成 5 表与 `figures/*.svg` |
| `missing_contract_fields`（开放契约缺自定义顶层字段） | 硬失败 (`exit 2`) | 补充 `/app/work/contract_values.json` 后执行 `finalize --finalize-values` |
| `exact_duplicates_retained_with_dedup_sensitivity` / `auto_exploratory_mode` | 软告警 (`warnings[]`) | 报告透明披露并附敏感性对照，恒保持 `completed` 与 `exit 0` |

## 七、只读 SQLite 规则与报告自检清单

- **SQLite 只读安全边界**：一律以 `mode=ro&immutable=1` + `PRAGMA query_only=ON` + 白名单 authorizer 打开，仅放行 `SELECT`、`WITH` 及只读元数据 `PRAGMA`（`table_info`/`table_list`/`database_list`/`index_list`/`foreign_key_list`）；若检测到未合并的 `-wal` 日志文件，立即中止报错而不读脏页。
- **AST 派生列白名单**：仅允许基本四则、幂次与 `abs`/`min`/`max`/`round`/`log`/`log10`/`sqrt`/`exp`/`pow` 数值运算，自动拦截一切属性访问、双下划线与任意函数调用。
- **多表覆写重跑**：同一 `/app/output/` 目录可安全重复执行 `analyze` 与 `finalize`，自动清理陈旧契约错误并原子替换 `result.json`。
- **报告自检清单（交付前逐项核对）**：
  1. `report.md` 采用清晰自然语言 + Markdown 表格（严禁倾倒原始 Python `dict` 或未排版 JSON）；
  2. 每项统计均标明分析模式（`confirmatory` 或 `auto_exploratory`）、真实样本量 `n`、原单位估计与 95% CI、效应量与方向；
  3. 若 `row_quality.csv` 记录存在精确重复组，报告必须并列展示含重复主结果与去重敏感性结果；
  4. 执行 `verify` 确认 0 `metric_drift`、0 `missing_imputed_in_cleaned`、0 `svg_fingerprint_mismatch`；
  5. 若 `case.json` 含自定义顶层契约字段，务必经 `finalize --finalize-values` 校验 `all_present: true` 后再结束。

详细统计公式见 [methodology.md](notes/methodology.md)，契约与故障恢复见 [contracts_recovery.md](notes/contracts_recovery.md)。
