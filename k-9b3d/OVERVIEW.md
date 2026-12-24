# `pv-pub-figure` 总览

面向光伏薄膜与光电材料表征的科研数据出版级可视化 Skill 包，采用 `advise → render → audit` 三阶段闭环：结合数据字典优先的图型顾问、9 类科研图渲染器（内置假设检验前提诊断、Okabe-Ito 色盲友好双编码、矢量字体嵌入与 2px 裁切检查）以及不重绘的独立重开一致性核验器。

## 目录结构

- `SKILL.md`：核心执行手册、多子图 JSON 骨架与 64 轮 / 900 秒节奏。
- `OVERVIEW.md`：本安装、结构与命令说明。
- `SUBMISSION.md`：任务定位、能力边界与离线合成样例测试记录。
- `LICENSE.txt`：MIT 许可协议。
- `notes/methodology.md`：列类型判定、替代图型拒绝原则、前提驱动显著性检验与 Okabe-Ito 双编码规范。
- `notes/contracts_recovery.md`：`layout.json` 根坐标分支、矢量字体嵌入、`audit` 独立重开核验与强制 `partial` 机制。
- `scripts/pub_figure_cli.py`：薄 CLI 入口（`advise` / `render` / `audit`）。
- `lib/chart_advisor.py`：CSV/TSV/只读 SQLite 与数据字典加载、5 类字段画像、图型推荐与拒绝理由、灰度亮度差检查。
- `lib/pub_renderer.py`：9 类科研图渲染、前提诊断与显著性括号、中英双语图注、零告警捕获与 2px 边墨裁切检测。
- `lib/reopen_auditor.py`：不重绘直接重开 PNG/SVG/PDF/图注/清单反查源表的独立核验器、合同交付与 `reproduce.py`。
- `sandbox/try_offline.py` & `sandbox/sample_figure_spec.json`：零残留离线全链路演示脚本与多子图光伏样例配置。
- `tests/`：单元测试与故障注入测试套件。

## 安装与依赖

- Python 3.9+。
- 推荐科学绘图与核验库：`matplotlib`、`scipy`、`Pillow`、`pymupdf`（所有非标准库导入均置于 `try/except ImportError` 内优雅降级，且 `pymupdf` 包裹在 `contextlib.redirect_stdout(sys.stderr)` 内）。

## 快速上手

```sh
python3 -B scripts/pub_figure_cli.py --help
python3 -B sandbox/try_offline.py
python3 -B -m unittest discover -s tests -v
```

## 命令与退出码表

| 子命令 | 核心作用 | 退出码 `0` | 退出码 `2` |
| --- | --- | --- | --- |
| `advise` | 画像源表与数据字典，输出图型建议与拒绝理由 | 顾问报告生成完成 | 缺源表或未合并 SQLite WAL |
| `render` | 渲染多子图并导出 SVG + PDF + ≥300 DPI PNG + 双语图注 | 零告警、无裁切且合同齐全（`completed`） | 缺绘图库、边墨裁切、运行告警或文件缺失（`partial`） |
| `audit` | 不重绘直接重开全部产物反查源表 `N`/均值与嵌入规范 | 全部子图与产物核验通过 | 任一子图不一致、分辨率/字体/裁切失败（强制写 `partial`） |
