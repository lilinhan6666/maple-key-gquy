# 方法与边界规范（`pv-paper-deck`）

## 1. 证据绑定、AST 派生指标与图谱区分

1. **逐页原文证据索引**：`ingest` 按物理页提取文本、旋转角度、图注（`Fig.`/`Figure`/`图`）与表注（`Table`/`表`），计算源文件 SHA-256。加密 PDF 与零文字层扫描 PDF 显式返回 `pdf_encrypted_unreadable` / `pdf_no_text_layer_scanned` 诚实降级。
2. **连续原文与 AST 验真**：每条证据 `{source, page, locator, quote, kind, confidence, supports, caveat}` 在 `build` 前校验 `quote` 存在于对应物理页原文；所有算术推导值必须声明于 `computed_metrics` 并经 `ast.parse(..., mode="eval")` 安全白名单求值核验，拦截编造差值或百分比。
3. **示意图与前人基线区分**：`kind: "schematic"` 提醒标注 `[Schematic]`；`kind: "prior_baseline"` 强制要求 `attribution`/`source` 显式归属。

## 2. 240-DPI 同栏裁图与原生 OOXML 学术组件

- **旋转页同栏裁图**：`crop_pdf_figure_same_column_240dpi` 依据题注在物理页上的坐标判定左栏/右栏/跨栏，向上截取同栏图像区并以 `240 DPI` 导出 PNG 嵌入幻灯片，兼容旋转页坐标系。
- **负值安全原生柱图**：调用 `python-pptx` 原生 `COLUMN_CLUSTERED` 图表后，在图表 XML 中显式写入 `<c:invertIfNegative val="0"/>` 与 `<c:crosses val="autoZero"/>`，避免负向衰减条（如 `ΔPCE = -1.4%`）被 PowerPoint/LibreOffice 错反色或坐标轴错位。
- **学术三线表与 KPI 卡**：原生表格仅启用顶线（1.5pt）、表头底线（1.0pt）与表尾底线（1.5pt），隐藏全部竖线；支持暗底模板自动反色高对比配色。
- **4 段互补讲稿防复读**：讲稿结构固定为开场、解读、限定过渡、Q&A 四段，同步写入 `<p:notesSlide>` 与 `speaker_notes.md`；当正文与讲稿词汇重叠率 `> 0.85` 时记录 `notes_body_high_duplication` 软告警。

## 3. 母版双字节锁与文本排布红线

- 读取 `.pptx`/`.potx` 模板时快照 `ppt/slideMasters/`、`ppt/slideLayouts/`、`ppt/theme/` 下全部 `.xml` 与 `_rels/*.rels` 原始字节和 SHA-256，并在保存后按原路径无损还原冻结字节，保证双字节级 SHA-256 100% 不变。
- 所有幻灯片文本框强制写入 `<a:noAutofit/>` 并移除 `<a:normAutofit>`/`<a:spAutoFit>`；中文/东亚文本同时设置 `run.font.name` 与 `<a:ea typeface="..."/>`；清除未用空占位符同时严格保留 `<a:fld>` 动态页码域。
