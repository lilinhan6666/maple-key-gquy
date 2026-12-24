# 版本快照、二次重开验真与故障恢复（`pv-deck-surgeon`）

## 1. 二次重开回读验真与逐字节回退

- `edit` 在写出目标 PPTX 后立即调用 `verify_deck_invariants` 重新打开 ZIP 与 `python-pptx` 文档：
  1. 核验全部 `ppt/slideMasters/`、`ppt/slideLayouts/`、`ppt/theme/`（`.xml` + `.rels`）SHA-256 一致；
  2. 核验全部未触及幻灯片 `ppt/slides/slideN.xml` SHA-256 100% 一致；
  3. 核验所有幻灯片零 `<a:normAutofit>`/`<a:spAutoFit>` 且封面不含内部 `case_id`；
  4. 确认新 PPTX 可无错二次打开读取。
- 一旦任一校验失败，立即用内存备份 `backup_bytes` 逐字节覆盖回退，设置 `rolled_back: true` 与 `status: "partial"`（退出码 `2`）。

## 2. 交付物与契约兼容

- 默认交付：修订后 `.pptx`、`change_log.md`、`slide_diff.json`、`content_map.json`、`reproduce.py`、`result.json`（及 `/app/work/versions/v0..vK.pptx`）。
- 若 `/input/case.json["output_contract"]` 声明 `allowed_files`，非白名单辅助文件自动留存 `/app/work`；`result.json` 实时核验磁盘文件计算 `all_present`。
- `render` 检测到缺失 LibreOffice 时记录软告警 `libreoffice_unavailable_keeping_editable_pptx`，绝不伪造 PDF。
