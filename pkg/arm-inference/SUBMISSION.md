# Arm Inference 提交说明

## 好任务
临床生物测定试验需要在预声明分析框架下完成双臂独立比较、多臂方差分析、受试者内前后配对对比、相关性评估、列联表风险比与多元回归，同时避免事后挑 p 值、按行序错配受试者以及遗漏重复观测敏感性检查。

## 好作品
- 主控引擎 [infer.py](infer.py) 与统计模块支持 `welch_t`/`student_t`/`mann_whitney`/`anova`/`welch_anova`/`kruskal`/`paired_t`/`wilcoxon`/`pearson`/`spearman`/`ols`/`fisher`/`chi_square`，覆盖只读 SQLite 投影、安全衍生列计算与 Holm 多重校正。
- 独立复算器 [recompute_check.py](recompute_check.py) 重读原始只读表复核全部检验统计量、效应量、HC3 回归标准误、Cook 影响点及图件样本成员一致性。
- 契约层 [_bundle.py](_bundle.py) 原生解析 JSON Schema、嵌套字段描述符与白名单路径，提供 `inspect` / `build` / `verify` 与 `--finalize-values` 原子落盘。

## 好效果
- 全量 `42/42` 洁净室单元测试与 `6/6` 离线守卫探针全部通过，涵盖缺失码保真、配对完整对计数、稀疏列联表 Fisher 回退与重算篡改拦截。
- 端到端完整交付 `cleaned.csv`、`descriptives.csv`、`posthoc.csv`、`assumptions.json`、`analysis_evidence.json`、矢量图与标准回执。
