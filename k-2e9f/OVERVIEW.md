# `pv-cell-clean` 总览

面向光伏薄膜与光电材料表征台账的声明式科研数据清洗与处理 Skill 包，采用 `init → spec → build → verify` 四步单核闭环，实现全量可追溯、可逆单位换算与确定性去重。

## 目录结构

- `SKILL.md`：核心执行手册、声明式 Spec 骨架与 64 轮 / 900 秒节奏。
- `OVERVIEW.md`：本安装、结构与命令说明。
- `SUBMISSION.md`：任务定位、能力边界与离线合成样例测试记录。
- `LICENSE.txt`：MIT 许可协议。
- `notes/methodology.md`：字符串首读、五态分离、真零守卫、`Decimal` SI 换算与四去重策略规范。
- `notes/contracts_recovery.md`：输出契约、`allowed_files` 隔离与独立重算核验说明。
- `scripts/cell_clean_cli.py`：薄 CLI 入口（`init` / `spec` / `build` / `verify`）。
- `lib/profile_and_parse.py`：多编码 CSV/TSV 与冻结只读 SQLite 画像、文本卫生修复、五态解析、`Decimal` 有理数 SI 换算与日期规整。
- `lib/dedup_and_build.py`：逐单元格变更账本、行级去向表与 4 种去重策略。
- `lib/verify_and_deliver.py`：Markdown 报告、`reproduce.py`、动态合同交付与独立反序核验。
- `sandbox/try_offline.py` & `sandbox/sample_spec.json`：零残留离线全链路演示脚本与光伏样例 Spec。
- `tests/`：单元测试与故障注入测试套件。

## 安装与依赖

- Python 3.9+（100% 纯标准库即可完成全部解析、`Decimal`/`Fraction` 单位换算、冻结 SQLite 读取、去重与核验，零外部依赖）。

## 快速上手

```sh
python3 -B scripts/cell_clean_cli.py --help
python3 -B sandbox/try_offline.py
python3 -B -m unittest discover -s tests -v
```

## 命令与退出码表

| 子命令 | 核心作用 | 退出码 `0` | 退出码 `2` |
| --- | --- | --- | --- |
| `init` | 只读画像原始表，写出 `profile.json`、`starter_spec.json` 与早期 `partial` 检查点 | 画像完成 | 缺输入文件或 SQLite 含未合并 WAL |
| `spec` | 静态校验已审校的清洗 Spec | 校验通过 | 含 `review_required: true` 或非法策略 |
| `build` | 执行全量清洗、换算、去重并产出数据与双账本 | 交付完成（`completed`） | 致命错误或零有效行（`partial`） |
| `verify` | 从 `/input` 重算核验交付 CSV 与反序行序不变性 | 完全一致 | 发现数据篡改或去重行序敏感 |
