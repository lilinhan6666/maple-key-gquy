# `pv-pub-figure` 作品说明

## 一、好任务

光伏薄膜与光电材料表征论文投稿（如钙钛矿器件不同退火温区 `300 K`/`350 K`/`380 K` 的 `PCE (%)` 分组对比、`Voc (V)` 与 `PCE (%)` 线性回归置信带、退火前后配对轨迹以及封装器件 ISO 日期稳定性演变）对科研插图有严格的出版级要求：不仅需要在绘图前依据字段尺度与数据字典合理选型（避免用饼图画无序类别或用并列柱图割裂时间序列），还必须兼顾色盲与黑白打印可读性、规范统计检验标星（拒绝样本不足时目测标星）、单/双栏期刊尺寸、矢量字体嵌入、300 DPI 位图无裁切以及与源数据的一致性复核。

常规绘图脚本往往存在四类痛点：（1）自动类型推断覆盖数据字典定义，把数字编码的等级列误画成连续坐标；（2）条形图截断 y 轴放大差异，或相邻配色在黑白打印下灰度混为一团；（3）不经正态/方差齐性检查随意做 t 检验，或在 `n < 3` 时强行画星号；（4）交付图件发生标签裁切、SVG 文字被转曲不可编辑，或图注中的 `N`/均值与原始数据不一致。

## 二、好作品与已知边界

`pv-pub-figure` 采用“数据画像图型顾问 → 出版渲染器 → 独立重开一致性核验器”三阶段闭环（`advise → render → audit`）：

1. **字典优先图型顾问与灰度亮度审计（`lib/chart_advisor.py`）**：只读接入 CSV/TSV 与冻结 SQLite（拦截未合并 `-wal` + `query_only` + 白名单授权），将字段归入 `continuous`/`nominal`/`ordinal`/`datetime`/`identifier`，**数据字典声明永远优先于自动推断**；同时输出推荐图型与明确的替代图型拒绝理由（无序类别拒饼图与折线、时序拒并列柱图、配对数据拒独立柱图）。Okabe-Ito 8 色色盲友好调色板按明暗交替排序，叠加线型/点形/纹理双编码，并实测相邻色块感知灰度亮度差 `delta_L >= 0.16`。
2. **9 类出版图渲染与前提驱动显著性标注（`lib/pub_renderer.py`）**：原生支持 `bar`（非负数据强制 `y=0` 零基线）、`box`、`violin`、`histogram`、`scatter`（含 OLS 回归线与精确 95% CI 带）、`line`（解析 ISO 日期为有序轴）、`paired`（配对连线）、`stacked_bar` 与 `heatmap`；支持单/双栏期刊画幅（`3.45 in` / `7.0 in`）、多子图粗体字母标识 `A, B, ...`、`> 8` 类别自动旋转与特殊根坐标 `/input/layout.json` 条件分支。当启用 `significance: true` 且各组 `n >= 3` 且非零方差时，先执行 Shapiro-Wilk 与 Levene 检验再自动择优运行 Student/Welch t、Mann-Whitney、ANOVA+Tukey 或 Kruskal+Dunn（Holm），绘制规范括号并生成中英双语独立图注 `captions.md`；`n < 3` 或零方差仅画描述图并显式记 `test: not run`。导出锁定 `pdf.fonttype = 42`、`svg.fonttype = 'none'`，同步输出 SVG + PDF + ≥300 DPI PNG + `reproduce.py`，全程捕获确保零 Matplotlib 运行告警并做 2px 边墨裁切自检。
3. **不重绘独立重开核验器（`lib/reopen_auditor.py`）**：`audit` 绝不重绘，直接重开 `/input` 源表与交付的 PNG/SVG/PDF/图注/清单，独立反查每子图各组 `N` 与均值、PNG 分辨率与 2px 边墨裁切、SVG 可编辑 `<text>` 节点、PDF 头部与字体表（`pymupdf` 包裹在 `redirect_stdout(sys.stderr)` 内安全导入）及双语图注要素；任一子图失败即退出 `2` 并强制将 `result.json` 置为 `"partial"`。

**已知边界**：（1）在缺少 `matplotlib` 的极简环境中 `render` 会明确返回 `partial` 而不输出伪图；（2）多子图高度受内容密度影响，若超多子图导致 2px 边墨裁切告警，可通过 `height_in` 或 `layout.json` 微调画布边距。

## 三、好效果

> **声明**：以上及下表全部为离线自建光伏合成样例与故障注入的实测结果，非官方隐藏案分。

在本地 Python 3.14 离线环境下，对 `pv-pub-figure` 执行 `--help`、零残留沙盒演示 `sandbox/try_offline.py` 与 `tests/` 全部 6 项多维单元及故障注入测试，结果 **6/6 全通过（0 失败、0 跳过）**；沙盒演示跑通 4 子图双栏 300 DPI 出版级多图（`box`+ANOVA/Tukey 显著性括号、`scatter`+OLS 95% CI 带、`paired` 轨迹、`line` ISO 日期）的 `advise → render → audit` 全链路，零运行告警、2px 裁切通过、独立重开核验通过且包内 0 残留。

| 离线合成测试 / 故障注入用例 | 对应模块与机制 | 实测观测结果 | 判定 |
| --- | --- | --- | --- |
| 数据字典覆盖自动推断 + 替代图型拒绝理由 | `advise_charts` | `batch_num` 锁定为 `nominal`；拒绝理由涵盖 `pie`/`grouped_bar`/`unpaired_bar` | 通过 |
| Okabe-Ito 相邻灰度亮度差 + 冻结 SQLite WAL 拦截 | `chart_advisor.py` | 最小相邻亮度差 `>= 0.16`；非空 `-wal` 被拒绝 | 通过/拦截 |
| `n < 3` 与零方差诚实停检（`test: not run`） | `run_assumption_driven_significance` | `n=2` 与常量组均返回 `test: not run`，正常 3 组自动选 ANOVA+Tukey | 拦截/通过 |
| 全部 9 类出版图 + `layout.json` 根坐标覆盖分支 | `render_publication_figure` | 9 类图与根坐标布局均 0 Matplotlib 告警、2px 无裁切、SVG/PDF/300DPI PNG 齐全 | 通过 |
| `> 8` 类别自动旋转 + `allowed_files` 白名单隔离 | `pub_figure_cli.py` | 10 批次柱图零裁切通过 `audit`，白名单外 `reproduce.py` 留存 `work` | 通过 |
| 独立重开 `audit` 拦截篡改均值 + PNG 顶边 2px 墨迹 | `audit_reopen_deliverables` | 同步捕获 `panel_group_mean_mismatch` 与 `reopen_png_border_clipping`，强制写 `status: "partial"` | 拦截 |
