# 独立 `review` 核验与逐字节回退（`pv-template-adapt`）

## 1. 母版双字节锁与保留媒体校验

- 目标模板（`.pptx`/`.potx`）在 `prepare` 阶段即锁定 `ppt/slideMasters/`、`ppt/slideLayouts/`、`ppt/theme/` 下全部 `.xml` 与 `_rels/*.rels` 字节 SHA-256；`build` 保存后无损还原冻结字节；`review` 独立重新计算比对。
- Mode A 下对所有 `"preserve"` 页内嵌媒体二进制记录 SHA-256，并在 `review` 中独立比对输出 PPTX 的 `ppt/media/` 与 `ppt/embeddings/` 集合，确保科研原图零压缩劣化与零丢失。

## 2. 独立 PDF 重渲染与逐字节回退

- `review` 在可用环境下通过 LibreOffice 无头导出真实 PDF 并用 PyMuPDF 逐页校验导出页数等于 PPTX 页数、无空白页且可见文本一致；缺失 LibreOffice 时诚实保留可编辑 PPTX 与 OOXML 核验，记录软告警而不伪造 PDF。
- 若 `review` 发现任一硬失败（母版篡改、AutoFit 违例、封面 `case_id`、WCAG `< 4.5:1`、图片比例误差 `> 2%` 或导出空白页）且存在旧备份 `prev_backup.pptx`，自动逐字节回退并返回退出码 `2` 与 `status: "partial"`。
