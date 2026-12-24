# OOXML 手术刀原位编辑规范（`pv-deck-surgeon`）

## 1. 存量稿微调 vs 模板新建严格分离

- 面对已有学术汇报稿，`edit` 坚持在原 PPTX 内部精准下刀，绝不推倒重建；只有在无底稿时才调用 `build` 基于模板新建。
- 每次 `edit` 自动保存编辑前原始快照 `versions/v0.pptx` 与递增快照 `versions/v1..vK.pptx`，确保任何一步都可审计与回溯。

## 2. 跨 Run 改字、`<a:fld>` 保护与 `<a:ea>` 东亚字体

1. PowerPoint 经常将同一词（如 `"Pervoskite "` + `"PV-007"`）拆分到多个 `<a:r>` 节点。`paragraph_replace_cross_run` 仅收集段落下的 `<a:r>` 节点拼接检索，命中后把新文本写入首段 `<a:t>` 并保留原 `<a:rPr>`（粗体、字色、超链接 `<a:hlinkClick>`），清空后续被覆盖片段，绝不破坏样式。
2. 遇到包含动态页码/日期域的 `<a:fld>` 节点时严格跳过，防止把页码域覆写成死文本。
3. 新文本含中文/东亚字符时，同步写入 `<a:ea typeface="Noto Sans CJK SC"/>`，并强制给文本框设置 `<a:noAutofit/>` 移除 `<a:normAutofit>`/`<a:spAutoFit>`。

## 3. 图表三方同步与三大运行期防崩陷阱

- **图表 XML + 内嵌 `.xlsx` + 负值保护三方同步**：`update_chart` 不仅更新图表 XML 的 `<c:strCache>`/`<c:numCache>`，还使用 `openpyxl` 同步更新内嵌 `.xlsx` 工作簿，并注入 `<c:invertIfNegative val="0"/>` 与 `<c:crosses val="autoZero"/>`，避免 PowerPoint 双击“编辑数据”时弹回旧数字。
- **防崩陷阱 1（裁切图换图）**：`swap_picture` 替换已裁切图片时强制重置 `crop_left/right/top/bottom = 0.0`（`reset_crop`），防止新图被旧 `<a:srcRect>` 剪切变形。
- **防崩陷阱 2（`old` 可选）**：`replace_text` 允许省略 `old` 直接替换或扩写整个段落文本。
- **防崩陷阱 3（空操作表）**：`operations: []` 直接返回 `status: "unchanged_verified"`（退出码 `0`），零冗余改写。

## 4. 未改动页 XML SHA-256 100% 锁定

- 在不发生插删重排时，编辑保存后立即将所有未触及页（`ppt/slides/slideN.xml`）及全部母版/版式/主题件（`.xml`+`.rels`）还原为原 ZIP 精确字节，并通过二次重开 `verify` 验证其 SHA-256 100% 不变。
