# `pv-template-adapt` 作品说明

## 一、好任务

在学术会议与课题组汇报中，光伏薄膜与光电材料研究团队经常面临两类模板适配需求：（1）**Mode A**：将已有 `4:3` 存量汇报稿整体迁移至机构 `16:9` 暗底或浅底目标模板，要求部分实测页面无损保留原科学正文、备注与内嵌图片/图表二进制，部分页面执行定向修订并产出逐页 diff；（2）**Mode B**：直接把论文 PDF（含 `PV-007` 器件 `380 K` 退火 `PCE = 24.6%`、`Voc = 1.18 V`、`Jsc = 25.4 mA/cm²` 与高分辨实验图）按目标机构模板风格重构为规范原生组件，同时满足母版双字节锁、零 AutoFit、2D 装饰区避让、暗底白底图托盘、WCAG `>= 4.5:1` 对比度与独立重渲染核验。

普通迁移脚本常造成五类质量事故：（1）改写目标模板的母版/版式/主题字节或开启 AutoFit 破坏字号层级；（2）为躲避角标而粗暴压扁整页正文区，或在暗底模板上把白底实验图直接贴成刺眼亮块；（3）标题、卡片正文与底栏三处机械复读同一句话，或页内/讲稿冒出原文找不到的科学数字；（4）对干净无溢出页面无故缩字，或把图片裁切拉伸变形超过 2%；（5）未重新核验导出 PDF 页数与可见文本一致性就放行交付。

## 二、好作品与已知边界

`pv-template-adapt` 采用源绑定双模式原生适配与独立重渲染闭环（`prepare → build → review`）：

1. **模板几何、WCAG 对比度与 2D 非侵入避让（`lib/template_geometry.py`）**：纯正则 `bytes.fromhex` 解码 `%XX` 关系路径（零网络导入）；快照目标 `.pptx`/`.potx` 的 `ppt/slideMasters/`、`ppt/slideLayouts/`、`ppt/theme/` 全部 `.xml` 与 `_rels/*.rels` 字节及 SHA-256；基于线性化 sRGB 逐格计算 WCAG `>= 4.5:1` 高对比前景色；`avoid_decorative_zones_2d` 仅对与装饰区实际矩形相交的单个对象做最小位移挪让，绝不压扁整页正文；`scale_box_4_3_to_16_9` 兼顾 `4:3 ↔ 16:9` 比例缩放与图片等比锁定；`fit_image_within_box_strict_ar` 保证图片比例误差 `<= 2%`；支持 300-DPI 论文真图裁剪。
2. **Mode A 迁移与 Mode B 七类原生组件（`lib/dual_mode_builder.py`）**：Mode A 支持逐页 `preserve`（保正文/备注与媒体二进制 SHA-256）与 `revise`（落盘 `page_diff.json`）；Mode B 原生构建 7 类组件（`cover` 禁印 `case_id`、`metric_banner`、`two_column`、`three_column`、`workflow_steps`、`visual_panel` 宽图 `AR>=1.6` 自动置顶且暗底白底图自动衬圆角白托盘、`data_table` 含基准/高亮行的三线表），内置防标题-卡片-底栏三处复读守卫与科学数字/单位/图号原文溯源校验；干净页 0 缩字，溢出页执行有界 `4×1pt` 微调守住角色字号底线且全稿写入 `<a:noAutofit/>` 与 `<a:ea>` 东亚字体。
3. **独立 `review` 重开核验与逐字节回退（`lib/review_and_deliver.py`）**：重算母版与保留页媒体 SHA-256、核查零 AutoFit/封面无 `case_id`/WCAG/AR，并调用 LibreOffice + PyMuPDF 核验实际导出 PDF 页数、零空白页与可见文本一致性；任一硬检查失败即逐字节回退备份并返回 `partial`。

**已知边界**：（1）缺失 LibreOffice 时诚实保留可编辑 PPTX 与 OOXML/哈希核验，记入软告警不伪造 PDF；（2）Mode A 保留页针对嵌入图片完成字节级哈希核验，复杂 SmartArt 需先转常规矢量或媒体后再迁移。

## 三、好效果

> **声明**：以上及下表全部为离线自建光伏合成样例与故障注入的实测结果，非官方隐藏案分。

在本地 Python 3.14 + `python-pptx` + `pymupdf` + LibreOffice 离线环境下，对 `pv-template-adapt` 执行 `--help`、覆盖 Mode A（`4:3 → 16:9`）与 Mode B（暗底模板 + 300-DPI 宽图白托盘 + 真实 PDF 审核）的零残留沙盒演示 `sandbox/try_offline.py` 与 `tests/` 全部 7 项单元及故障注入测试，结果 **7/7 全通过（0 失败、0 跳过）**，包内 0 静态二进制与 0 残留。

| 离线合成测试 / 故障注入用例 | 对应模块与机制 | 实测观测结果 | 判定 |
| --- | --- | --- | --- |
| 纯正则 `%XX` 解码 + 5 种明暗背景 WCAG + AR `<= 2%` | `template_geometry.py` | 5 种背景对比度均 `>= 4.5:1`，缩放比例误差 `<= 0.02` | 通过 |
| 2D 非侵入式装饰避让 + `4:3 → 16:9` 等比缩放 | `avoid_decorative_zones_2d` | 未相交正文框纹丝不动，相交标题框精确下移；图片长宽比 0 畸变 | 通过 |
| 干净页 0 缩字 + 有界 `4×1pt` 微调 + 防三处复读 | `dual_mode_builder.py` | 干净文本 `steps=0`；长文本最多缩 4 步且不破 `12pt` 底线；三处复读被拦截 | 通过/拦截 |
| Mode B 全 7 类原生组件 + 暗底宽图置顶与白托盘 | `build_mode_b_native_components` | 7 页零 AutoFit、全部 WCAG 通过、暗底白图自动生成 `roundRect` 白托盘 | 通过 |
| Mode A `preserve` 媒体 SHA-256 锁定 + `revise` diff | `build_mode_a_migration` | 保留页媒体二进制 SHA-256 100% 匹配，`page_diff` 准确记录修订 | 通过 |
| 未溯源数字 / 三处复读 / 封面 `case_id` / 母版篡改注入 | `verify_scientific_source_binding` / `review` | 同步拦截 `99.9%` 编造数、三处复读、`case_id` 泄露与 `slideMaster1.xml` 篡改 | 拦截 |
