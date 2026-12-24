# `pv-deck-surgeon` 作品说明

## 一、好任务

科研汇报与论文答辩前夕，光伏薄膜与光电材料研究组往往已有成熟的 PPTX 存量底稿（包含机构母版、原生柱图、三线表与部分裁切电镜图），仅需执行定向手术刀级修改：修正错字并补写中文术语、更新某个表格单元格的 `PCE (%)` 实测值、将柱图数据更新为含负向衰减的最新版、替换裁切后的图片或调整页序。

常规重写脚本常引发五类灾难性破坏：（1）粗暴清稿重建导致原母版、版式、主题或未修改页被无故改写；（2）跨 `<a:r>` 改字丢失粗体/配色/超链接，或误把动态页码域 `<a:fld>` 覆写成静态文字，中文缺少 `<a:ea>` 回退乱码；（3）只改图表 XML 缓存而不更新内嵌 `.xlsx` 工作簿，导致 PowerPoint 双击编辑数据时弹回旧值；（4）直接替换已裁切图片未清空 `<a:srcRect>` 裁切框导致图像错位剪切，或未处理空操作表与可选 `old` 参数直接崩溃；（5）修改后缺乏二次重开回读验真与逐字节回退机制。

## 二、好作品与已知边界

`pv-deck-surgeon` 采用极简 8 子命令 OOXML 手术刀工具箱（`inspect / extract / edit / build / render / check / verify / diff`）与三模块分层架构：

1. **OOXML 手术刀内核与未改页锁定（`lib/ooxml_scalpel.py`）**：纯正则 `bytes.fromhex` 解码 `%XX` 关系路径（零网络模块导入）；编辑前完整快照 `ppt/slideMasters/`、`ppt/slideLayouts/`、`ppt/theme/`（`.xml`+`.rels`）及每一页 `ppt/slides/slideN.xml` 的原始字节与 SHA-256；跨 `<a:r>` 改字保留 `<a:rPr>` 粗体/字色/超链接、中文自动补写 `<a:ea typeface="..."/>`、严格跳过 `<a:fld>` 动态页码并强制 `<a:noAutofit/>`。
2. **图表三方同步、防崩护栏与版面编排（`lib/chart_and_slides.py`）**：`update_chart` 同步更新图表 XML 缓存、通过 `openpyxl` 同步内嵌 `.xlsx` 工作簿并注入 `invertIfNegative="0"` 与 `crosses="autoZero"`；`swap_picture` 自动执行 `reset_crop` 清零旧裁切框；`replace_text` 支持省略 `old` 整段改写或扩写；空操作表直接返回 `unchanged_verified`；支持插页、删页、重排映射以及独立模板新建 `build`。保存后按原字节无损还原冻结母版与全部未改动页 XML。
3. **版本快照、二次重开验真与逐字节回退（`lib/verify_diff_render.py`）**：每次 `edit` 自动落盘 `versions/v0..vK.pptx`、`change_log.md`、`content_map.json`（支持对照源文核对页内数值）、`slide_diff.json` 与 `reproduce.py`，随即二次重开 PPTX 验真母版与未改动页 SHA-256 及零 AutoFit/封面无 `case_id`，一旦任一校验失败立即逐字节回退至原备份；`render` 调用真实 LibreOffice + PyMuPDF 检查空白页，缺渲染器时诚实保留可编辑 PPTX 不伪造 PDF。

**已知边界**：（1）发生插页、删页或重排时由于 `ppt/slides/slideN.xml` 编号会重映射，未改页锁自动切换为基于内容 diff 与母版/版式/主题字节锁；（2）缺失 `openpyxl` 时内嵌工作簿同步回退至 `python-pptx` 原生 `chart.replace_data`；（3）对于存量原稿中未触及页本身已自带的 `<a:spAutoFit/>`，为 100% 维护未改动页原始 XML SHA-256 不变，审计器保留其原字节并记录 `untouched_slide_preexisting_autofit_preserved` 软告警，而所有被修改页均严格强制 `<a:noAutofit/>` 零 AutoFit。

## 三、好效果

> **声明**：以上及下表全部为离线自建光伏合成样例与故障注入的实测结果，非官方隐藏案分。

在本地 Python 3.14 + `python-pptx` + `openpyxl` 离线环境下，对 `pv-deck-surgeon` 执行 `--help`、零残留沙盒演示 `sandbox/try_offline.py` 与 `tests/` 全部 4 项多维单元及故障注入测试，结果 **4/4 全通过（0 失败、0 跳过）**；沙盒演示一次性跑通 `inspect`、`edit`（跨 run 改字 + 表格更新 + 含负值图表与内嵌 `.xlsx` 三方同步）、`verify`、`check` 与 `diff` 全命令链，实测第 3 页 `unchanged_xml_locked` 100% 保持原哈希、`versions/v0.pptx` 与 `v1.pptx` 完整落盘，包内 0 静态二进制与 0 文件残留。

| 离线合成测试 / 故障注入用例 | 对应模块与机制 | 实测观测结果 | 判定 |
| --- | --- | --- | --- |
| 跨 run 改字保粗体/超链接/`<a:ea>` + 跳过 `<a:fld>` | `paragraph_replace_cross_run` | 命中跨 run 文本，保留 `hlinkClick` 与 `slidenum` 域，写入 `<a:ea>` | 通过 |
| 三大防崩护栏（`reset_crop` / 可选 `old` / 空操作） | `apply_surgical_edits` | 换图 `crop_left=0.0`；无 `old` 成功扩写；空操作返 `unchanged_verified` | 通过 |
| 图表 XML + 内嵌 `.xlsx` + 负值保护三方同步 | `_sync_chart_three_way` | `chart1.xml` 与内嵌 `.xlsx` 同步写入 `[19.6, 22.0, 24.6, -1.4]` 及 `invertIfNegative=0` | 通过 |
| 插页 / 删页 / 重排 + 模板新建 | `apply_surgical_edits` / `build` | `[S1,S2,S3]` 经插删重排精确变为 `[S1,S4,S3]` | 通过 |
| 未改动页 XML SHA-256 锁定 + 篡改注入 + 数值溯源 | `verify_deck_invariants` / `content_map` | 未改页 `unchanged_xml_locked`；篡改 `slide2.xml` 被精准拦截；检出未溯源 `24.9%` | 通过/拦截 |
