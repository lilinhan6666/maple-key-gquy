# `pv-paper-deck` 作品说明

## 一、好任务

将光伏薄膜与光电材料表征论文（如 `380 K` 退火调控钙钛矿器件 `PV-007` 的 `PCE (%)`/`Voc (V)`/`Jsc (mA/cm²)`/`FF (%)` 及千小时老化衰减论文）转化为可直接用于组会或学术会议的 PPTX 汇报稿，核心挑战不在“能拼出几张幻灯片”，而在五项严苛学术工程约束：（1）严格遵守赛题页数与汇报时长约束，绝不自行多塞一页；（2）页内每一个实测数字、派生差值与前人基线必须可溯源到论文物理页连续原文，杜绝幻觉数字；（3）保留机构 `.pptx`/`.potx` 模板的母版/版式/主题字节不动，绝不开启 `<a:normAutofit>`/`<a:spAutoFit>` 破坏字号，中文必须绑定 `<a:ea>` 字体且封面严禁泄露内部 `case_id`；（4）原生柱图面对负向衰减条（如 `ΔPCE = -1.4%`）不能出现反色或轴错位，旋转页 PDF 论文插图需按同栏题注精准 240-DPI 裁图；（5）讲稿与正文互补而非机械复读，且实投渲染退化时可逐字节回退。

## 二、好作品与已知边界

`pv-paper-deck` 采用证据先行四阶段闭环（`ingest → profile → build → render-audit`）与三模块分层实现：

1. **论文按页索引、240-DPI 同栏裁图与模板画像（`lib/ingest_and_profile.py`）**：同步检索 `case` 顶层、`output_contract` 与 `constraints` 读取精确页数与时长；按物理页建立文本、图注、表注索引与源 SHA-256，遇到加密或无文字层扫描 PDF 诚实降级；支持 240-DPI 旋转页同栏题注裁图；读取 `.pptx`/`.potx` 模板或 `starting_deck` 时快照 `ppt/slideMasters/`、`ppt/slideLayouts/`、`ppt/theme/` 下全部 `.xml` 与 `_rels/*.rels` 字节及 SHA-256，识别暗底、装饰保护区与 `fc-match` 字体状态（纯正则 `bytes.fromhex` 解码 `%XX`，零网络导入）。
2. **证据/AST 验真与原生 OOXML 学术组件（`lib/deck_builder.py`）**：核验连续原文证据 `{source, page, locator, quote, kind, confidence, supports, caveat}` 与前人基线归属；对 `computed_metrics` 执行 AST 白名单求值验真；原生生成学术三线表、KPI 指标卡以及显式写入 `<c:invertIfNegative val="0"/>` 和 `<c:crosses val="autoZero"/>` 的负值安全原生柱图；统一写入 `<a:noAutofit/>`、双写 `run.font.name` + `<a:ea>`、清理未用空占位符并保留 `<a:fld>` 页码域；保存后无损还原冻结母版/版式/主题原始字节；4 段结构化互补讲稿同步写入 `<p:notesSlide>` 与 `speaker_notes.md` 并计算正文-讲稿词汇重叠率。
3. **OOXML 不变量与实投渲染审计（`lib/render_and_audit.py`）**：核查母版 SHA-256、零页面 AutoFit、封面零 `case_id` 与精确页数；调用真实 LibreOffice (`soffice`) + PyMuPDF 导出 PDF/PNG 检测空白页与边缘溢出（缺失渲染器时诚实保留可编辑 PPTX 与结构校验，绝不伪造 PDF）；改坏立即逐字节回退至前一备份，输出 `report.md`、`reproduce.py` 与动态 `result.json`。

**已知边界**：（1）扫描件无文字层或加密 PDF 需先经外部 OCR/解密再入管道，本包诚实返回 `partial` 不捏造内容；（2）未安装 `fc-match`（如 Windows 主机）或未安装 LibreOffice 的精简容器仅记录软告警，不阻断可编辑 PPTX 交付。

## 三、好效果

> **声明**：以上及下表全部为离线自建光伏合成样例与故障注入的实测结果，非官方隐藏案分。

在本地 Python 3.14 + `python-pptx` + `pymupdf` + LibreOffice 离线环境下，对 `pv-paper-deck` 执行 `--help`、动态构造 PDF 与模板的零残留沙盒演示 `sandbox/try_offline.py` 与 `tests/` 全部 5 项多维单元及故障注入测试，结果 **5/5 全通过（0 失败、0 跳过）**；沙盒演示完成 3 页光伏论文 PPT 的 `ingest → profile → build → render-audit` 全链路并经真实 LibreOffice 导出核验，包内 0 静态二进制与 0 文件残留。

| 离线合成测试 / 故障注入用例 | 对应模块与机制 | 实测观测结果 | 判定 |
| --- | --- | --- | --- |
| 纯正则 `%XX` 中文路径解码 + 多层级页数/时长读取 | `ingest_and_profile.py` | `%E5%85%89%E4%BC%8F%20fig.png` 无损解码；精确解析 `max_slides`/`page_count` | 通过 |
| 原文引文失实 / AST 算式篡改 / 封面含 `case_id` / 多页注入 | `verify_slide_evidence_and_metrics` | 4 类硬错误同步拦截；正文-讲稿高复读触发 `notes_body_high_duplication` 软告警 | 拦截/告警 |
| 无文字层扫描 PDF 诚实降级 + 90° 旋转页 240-DPI 裁图 | `ingest_paper_source` / `crop_pdf` | 扫描件返回 `pdf_no_text_layer_scanned`；旋转页精准 240-DPI 同栏裁图 | 降级/通过 |
| 母版 SHA-256 锁定 + 零 AutoFit + `<a:ea>` + 负值柱图 XML | `build_paper_deck_pptx` | 母版双字节一致，图表含 `invertIfNegative val="0"` 与 `crosses val="autoZero"` | 通过 |
| 篡改 `slideMaster1.xml` + 注入 `normAutofit` + 逐字节回退 | `audit_pptx_ooxml_invariants` / `rollback` | 拦截篡改并逐字节恢复至原版 `orig_bytes` | 拦截/回退 |
