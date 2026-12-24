# `pv-deck-surgeon` 总览

面向光伏薄膜与光电表征汇报稿的 OOXML 手术刀级 PPTX 生成与原位编辑 Skill 包，提供 `inspect / extract / edit / build / render / check / verify / diff` 八个正交子命令，兼顾存量稿零破坏微调与模板新建。

## 目录结构

- `SKILL.md`：核心命令手册、手术刀 JSON 操作骨架与 64 轮 / 900 秒节奏。
- `OVERVIEW.md`：本安装、结构与命令说明。
- `SUBMISSION.md`：任务定位、能力边界与离线合成样例测试记录。
- `LICENSE.txt`：MIT 许可协议。
- `notes/methodology.md`：跨 run 改字、`<a:fld>` 保护、图表 XML+xlsx 三方同步、`reset_crop` 与未改页 SHA-256 锁定原理。
- `notes/contracts_recovery.md`：版本快照、二次重开验真、逐字节回退与动态契约交付说明。
- `scripts/deck_surgeon_cli.py`：薄 CLI 入口（8 个子命令）。
- `lib/ooxml_scalpel.py`：纯正则 `%XX` 解码、母版与逐页 XML SHA-256 快照、跨 run 改字保样式与 `<a:ea>` 注入。
- `lib/chart_and_slides.py`：表单元格编辑、图表 XML+内嵌 `.xlsx` 三方同步、`reset_crop` 换图、插删重排与模板新建。
- `lib/verify_diff_render.py`：二次重开核验、`slide_diff.json`、`content_map.json`、LibreOffice 渲染、变更日志与 `reproduce.py`。
- `sandbox/try_offline.py` & `sandbox/sample_ops.json`：零残留离线演示脚本与光伏编辑操作样例。
- `tests/`：单元测试与故障注入测试套件。

## 安装与依赖

- Python 3.9+；推荐库：`python-pptx`、`openpyxl`（同步内嵌 `.xlsx` 工作簿）、`pymupdf`（包裹于 `redirect_stdout(sys.stderr)`）与系统 `soffice`（缺失时诚实降级不伪造 PDF）。

## 快速上手

```sh
python3 -B scripts/deck_surgeon_cli.py --help
python3 -B sandbox/try_offline.py
python3 -B -m unittest discover -s tests -v
```

## 命令与退出码表

| 子命令 | 核心作用 | 退出码 `0` | 退出码 `2` |
| --- | --- | --- | --- |
| `inspect` / `extract` | 解析 PPTX 结构或输出 `content_map.json` 对照源文数值 | 完成 | 文件不可读 |
| `edit` | 执行手术刀原位编辑、留存 `versions/v0..vK.pptx` 并二次重开核验 | `completed` 或 `unchanged_verified` | 目标未命中、锁校验失败（自动回退） |
| `build` | 基于模板新建 PPTX 并锁定母版/版式/主题字节 | 完成 | 配置非法 |
| `verify` / `check` / `render` / `diff` | 核验 SHA-256 与零 AutoFit、实投预览或输出逐页 diff | 全部通过 | 篡改、AutoFit 违例或空白页 |
