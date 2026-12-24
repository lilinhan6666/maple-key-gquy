# 契约解析、实投渲染与逐字节回退（`pv-paper-deck`）

## 1. 精确页数与时长解析

- `resolve_slide_count_and_duration` 依次检索 `case.json` 顶层、`case["output_contract"]` 与 `case["constraints"]` 中的整数页数键（`slide_count`/`page_count`/`num_slides`/`exact_slides`/`max_slides`）与时长键（`duration_seconds`/`seconds`/`duration_minutes`）。一旦声明精确页数，生成页数必须 100% 严格相等，严禁自动追加多余封面/致谢页。
- 封面第 1 页强检严禁出现内部 `case_id`。

## 2. LibreOffice + PyMuPDF 实投渲染与回退

- 若系统存在 `soffice`/`libreoffice`，在独立临时用户配置目录下执行无头转 PDF，并由 `pymupdf` 逐页导出 150-DPI 预览 PNG、检测纯空白页与越界文本块。
- 若系统缺失 `soffice`，记录软告警 `libreoffice_unavailable_keeping_editable_pptx_no_fake_pdf`，保留可编辑 PPTX 与完整 OOXML 结构校验，绝不伪造 PDF，且硬校验全过时仍返回 `completed`。
- 若改版后 `ooxml_audit` 或 `render_audit` 失败且存在旧版备份字节 `prev_backup.pptx`，立即逐字节回退（`rollback_if_degraded`）并返回 `partial`（退出码 `2`）。

## 3. 软告警与硬失败分离

| 类别 | 触发条件 | `status` | 退出码 |
| --- | --- | --- | --- |
| 硬失败 | 加密/无字层 PDF、原文引文失实、AST 计算误差、页数不符、封面泄露 `case_id`、母版哈希改动、页面含 AutoFit、空白页、必交文件缺失 | `"partial"` | `2` |
| 软告警 | 模板冻结区自带 AutoFit 已保留、缺失 `fc-match`/LibreOffice、正文与讲稿重复度偏高、轻微边缘溢出提醒 | `"completed"`（硬校验全过） | `0` |
