# Assay Cell Trace 提交说明

## 好任务
临床生物分析导出的 CSV/TSV 常混杂 UTF-16/BOM 编码、全角零宽字符、跨单位读数（如 `ng/mL` 与 `mg/L`）、检出限删失记号（`<LOD`/`<LOQ`）、区间值及重复批次记录。本技能致力于在不插补缺失值、不误删实测零的前提下实现单元格级可溯源清洗。

## 好作品
- 主入口 [clean_grid.py](clean_grid.py) 与计量模块 [_quantities.py](_quantities.py)、[_quality.py](_quality.py) 精确区分 `observed`/`missing`/`not_detected`/`censored`/`invalid` 五类状态，保护前导零编号与温标偏置换算，并提供 `exact`/`hold`/`most_complete`/`authority` 四种去重策略。
- 独立复核器 [audit_cells.py](audit_cells.py) 逐单元格核对 `accepted.csv`、`conflicts.csv`、`state_audit.csv` 与 `coordinates.jsonl`，拒绝静默改写原表或遗漏冲突记录。
- 内置 [_receipts.py](_receipts.py) 支持 `inspect` / `build` / `verify` 与 `--finalize-values` 原子契约收口，并附带独立 [reproduce.py](reproduce.py) 与 `6/6` 故障探针。

## 好效果
- 全部 `31/31` 洁净室单元测试与 `6/6` 守卫探针通过，实测零值保护、删失限方向换算、多行引号单元格与受限文件白名单均准确通过。
- 端到端验证支持从只读勘查、`partial` 待补值提示到 `--finalize-values` 一次收口至 `completed` 与 `contract_valid=true`。
