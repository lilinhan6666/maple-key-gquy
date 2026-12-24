# 独立重开核验、布局覆盖与契约恢复（`pv-pub-figure`）

## 1. 特殊根坐标 `layout.json` 条件分支

- 若 `/input/layout.json`（或 `--layout` 参数）存在且提供 `panels: [{"rect": [x, y, w, h]}, ...]` 归一化画布坐标，`render` 自动切换至根坐标分支调用 `fig.add_axes(rect)` 精确落位，并在 `figure_manifest.json` 中记录 `used_layout_override: true` 与每个子图的 `layout_rect`。

## 2. 独立重开一致性核验器（`audit`）

`audit` **不重绘任何图件**，直接独立重开 `/app/output/` 交付物与只读 `/input` 源表逐项核查：
1. **数据反查**：从原始源表重算每个子图各组 `N` 与均值，核对与 `figure_manifest.json` 的偏差（容差 `1e-4`）。
2. **PNG 分辨率与 2px 裁切**：重开 PNG 核验像素宽 `>= 295 * width_in`（达到 300 DPI 标准）且外缘 2px 无非背景墨迹裁切。
3. **SVG 可编辑性**：重开 SVG XML 确认存在 `<text>` 节点（未被转曲成纯路径）。
4. **PDF 矢量与字体**：校验 `%PDF-` 头部及非空页数；安装 `pymupdf` 时（在 `contextlib.redirect_stdout(sys.stderr)` 内安全导入）核查页数与字体嵌入表。
5. **双语图注要素**：核验 `captions.md` 同时包含中文图注、English Caption 与样本量 `n=` 等核心要素。

## 3. 任一子图失败即强制 `partial`

- 只要任一子图或交付物未通过 `audit`，`audit` 立即以退出码 `2` 返回并同步将 `/app/output/result.json` 的 `status` 强制覆写为 `"partial"`，绝不放行带错图件。
- 严格遵循 `allowed_files` 白名单隔离：未声明白名单时完整交付图件、`captions.md`、`figure_manifest.json`、`reproduce.py` 与 `result.json`；声明白名单时非白名单辅助文件留在 `/app/work`。
