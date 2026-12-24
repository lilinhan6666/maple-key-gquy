# 输出契约、沙盒隔离与防篡改审计（`pv-study-flow`）

## 1. 三目录严格隔离与动态契约

- `/input` 绝对只读；`/app/work` 存放 `scan.json`、`audit_report.json` 及受白名单过滤的中间文件；`/app/output` 仅保留洁净交付物。
- `result.json` 动态解析 `/input/case.json["output_contract"]`，原样保留 `case_id`，逐一核对磁盘文件存在且非空以实时计算 `deliverables.all_present`。
- 无 `allowed_files` 限制时默认交付完整证据包（`metrics.json`、`exclusions.json`、`analysis_members.json`、`plots_manifest.json`、`plots/*.png`、`report.md`、`reproduce.py`、`result.json`）；合同指定 `allowed_files` 时，白名单外文件自动留在 `/app/work`。

## 2. 独立防篡改重算审计（`audit`）

即使传入 `--no-hash-check` 关闭文件哈希比对，`audit` 仍直接从只读 `/input` 重新加载原始 CSV/TSV/SQLite，重跑全部清洗、联表、派生与统计推断，并逐项核验：

1. **分母与队列流转一致性**：核对 `raw_n`、`excluded_n`、`analytic_n` 及每项检验 `n` 与重算值完全一致。
2. **指标、p 值与 CI 半宽防篡改**：核对每项主估计值、统计量、`p_value`/`p_value_hc3` 以及 95% 置信区间上下界与半宽 `(ci_high - ci_low) / 2`，拦截任何手工改数或错算半宽。
3. **图-检验成员一致性**：核对 `plots_manifest.json` 中每幅推断图的 `plotted_keys` 与对应重算检验 `included_keys` 集合严格相等。
4. **报告防退化**：核对 `report.md` 中的队列样本数一致且不存在原始 Python `dict` 倾倒。

## 3. 软告警与硬失败分离

| 类型 | 触发条件 | `status` | 退出码 |
| --- | --- | --- | --- |
| 硬失败 | 未合并 SQLite WAL、只读授权拒绝、m:m 联表膨胀、不安全 AST 派生、零有效样本、审计发现篡改/半宽错误/分母失配/图-检验脱节、合同必交文件缺失 | `"partial"` | `2` |
| 软告警 | 歧义日期原样保留、软越界告警、双源镜像轻微差异、缺少 `matplotlib`（合同未要求 PNG）、`--no-hash-check` 提醒 | `"completed"`（硬校验全过） | `0` |
