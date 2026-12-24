# 输出契约、路径适配与故障恢复（`pv-series-unify`）

## 1. 动态路径适配与三目录隔离

- `/input` 绝对只读；`/app/work` 放置 `inspect.json`、`plan.json`、`missing_figure_briefs.json`、`applied_manifest.json` 与可选预览图；`/app/output` 仅保留洁净交付物。
- 自动适配 `output_contract` 中的**扁平路径**（如 `fig1.svg`）与**嵌套路径**（如 `figures/fig1_architecture.svg`），并在 `result.json` 中逐文件实算 `deliverables.all_present`。
- 未设置 `allowed_files` 时默认一并交付 `locked_style.json`、`locked_assets.json`、`report.md`、`reproduce.py` 与 `result.json`；若合同声明 `allowed_files`，白名单外辅助文件自动留在 `/app/work`。

## 2. 软告警与硬失败边界

| 类型 | 判定条件 | 最终 `status` | 退出码 |
| --- | --- | --- | --- |
| 硬失败 | 必交图未回填、`<use>` 断链、非 `<defs>` 节点跑色、`required_counts` 不匹配、科学标签丢失、`<style>` 未剥离、继承锁哈希失配、合同必交文件缺失 | `"partial"` | `2` |
| 软告警 | 缺少 `resvg_py`/`cairosvg` 且合同未要求 PNG、轻度文本间距提醒、Path C 栅格嵌入可编辑性提示 | `"completed"`（硬校验全过） | `0` |

## 3. 故障恢复指南

1. **`unfilled_required_figure`**：查看 `/app/work/missing_figure_briefs.json`，使用 Path B `compose` 或外部生成 SVG/PNG 后通过 `--backfill` 重跑 `apply` 与 `verify`。
2. **`asset_required_count_mismatch`**：检查 `assets_map.json` 中的 `keywords`/`aliases` 是否覆盖无标签 `<g>` 组内文案，或检查 `compose` 节点是否绑定对应 `asset`。
3. **`broken_use_ref` / `off_palette_color`**：确认自定义回填 SVG 已走 `--backfill` 的 `generated_svg` 通道自动经过 Path A 归一化。
4. **`inherited_style_tampered_sha256_mismatch`**：重新指向未被手工修改的上批次 `locked_style.json` 目录。
