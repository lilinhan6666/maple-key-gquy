# 科研可视化方法与出版规范（`pv-pub-figure`）

## 1. 数据字典优先与图型拒绝原则

1. `advise` 将每列归入 `continuous`、`nominal`、`ordinal`、`datetime`、`identifier` 五类；一旦 `/input/data_dictionary.json`（或 `.csv` / `schema.json`）声明了列类型，**字典定义永远优先于自动推断**（例如把数字编码的 `anneal_grade` 锁定为 `ordinal` 或 `nominal`）。
2. 每条推荐都附带显式的替代图型拒绝理由：无序类别严禁饼图（人眼角度估计误差大）与折线图（捏造类别间连续顺序）；ISO 时间序列严禁并列柱图（割裂时间连续性）；配对前后测数据严禁仅画独立柱图（掩盖单器件演变轨迹）。

## 2. 9 类出版图型与视觉无障碍编码

- 支持 9 类常用图型：`bar`（非负数据强制 `y = 0` 零基线）、`box`（叠加离散观测点）、`violin`、`histogram`、`scatter`（附 OLS 回归线与精确 95% 置信带）、`line`（解析 ISO 日期为有序时间轴）、`paired`（配对连线轨迹）、`stacked_bar`、`heatmap`。
- 采用 Okabe-Ito 8 色色盲友好调色板并强制双编码（线型 `linestyle` / 点形 `marker` / 纹理 `hatch`），同时计算相邻色块感知灰度亮度 `L = 0.2126 R + 0.7152 G + 0.0722 B` 差值确保黑白打印仍可区分；类别数 `> 8` 时自动将横轴标签旋转 `45°`。

## 3. 前提诊断与真实显著性标注

- 仅当 `significance: true` 且**每组样本量 `n >= 3` 且存在非零方差**时才执行假设检验：
  - 先用 Shapiro-Wilk 检验各组正态性，用 Levene 检验方差齐性；
  - 2 组：正态且方差齐选 `Student's t-test`，正态方差不齐选 `Welch's t-test`，非正态选 `Mann-Whitney U`；
  - `k >= 3` 组：正态且方差齐选 `One-way ANOVA + Tukey HSD`，否则选 `Kruskal-Wallis + Dunn (Holm)`；
  - 绘制规范显著性括号（`*` `p<0.05`、`**` `p<0.01`、`***` `p<0.001`、`ns`），并在独立中英双语图注写清检验名、各组 `n`、误差棒定义（`SD`/`SEM`/`95% CI`）、`p` 与 `alpha`。
- 任一组 `n < 3` 或全组零方差时仅绘制描述图并记录 `test: not run` 与跳过原因，绝不目测标星。

## 4. 出版导出规范

- 画幅默认适配期刊单栏（`3.45 in`）或双栏（`7.0 in`），多子图左上角统一标注粗体大写字母 `A, B, C, ...`。
- 锁定 `pdf.fonttype = 42`（TrueType 嵌入）与 `svg.fonttype = 'none'`（保留真实可编辑 `<text>`），同步导出 `.svg`、`.pdf` 与 `>= 300 DPI` `.png`，在 `warnings.catch_warnings` 监控下保证零 Matplotlib 运行告警，并对导出 PNG 外缘 2px 执行边墨裁切自检。
