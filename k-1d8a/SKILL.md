---
name: pv-deck-surgeon
description: 学术PPT生成与OOXML手术刀原位编辑：跨run改字保样式与<a:ea>、图表XML+内嵌xlsx三方同步、reset_crop换图、未改页SHA-256 100%锁定与版本快照回退。
---

# `pv-deck-surgeon` · 学术 PPT 生成与编辑

极简多子命令 OOXML 手术刀工具箱（`inspect / extract / edit / build / render / check / verify / diff`）：严格区分**存量稿原位微调**（绝不推倒重建）与**模板新建**（`build`）；母版/版式/主题 `.xml`+`.rels` 与**全部未改动页原始 XML SHA-256 100% 锁定**，编辑后自动二次重开回读验真，失败立即逐字节回退并留存 `versions/v0..vK.pptx`、`change_log.md`、`content_map.json`、`slide_diff.json` 与 `reproduce.py`。

## 一、工作流与 64 轮 / 900 秒预算分配

| 阶段 | 子命令 | 预算 | 关键产物 |
| --- | --- | --- | --- |
| 1. 探测提取 | `inspect` / `extract` | 1–8 轮 / ≤80s | `/app/work/inspect.json`, `content_map.json` |
| 2. 手术刀编辑 / 新建 | `edit`（或 `build`） | 9–36 轮 / ≤420s | `/app/output/*.pptx`, `work/versions/v0..vK.pptx`, `change_log.md`, `slide_diff.json` |
| 3. 核验渲染对照 | `verify` / `check` / `render` / `diff` | 37–56 轮 / ≤280s | `/app/work/*.pdf`, `slides_png/*.png`, `result.json` |

## 二、标准命令块

```sh
PKG=/skills/weekly-skill
[ -d "$PKG/scripts" ] || PKG=.
python3 -B "$PKG/scripts/deck_surgeon_cli.py" inspect --pptx /input/draft.pptx --work-dir /app/work
python3 -B "$PKG/scripts/deck_surgeon_cli.py" extract --pptx /input/draft.pptx --work-dir /app/work
python3 -B "$PKG/scripts/deck_surgeon_cli.py" edit --pptx /input/draft.pptx --ops /app/work/ops.json --input-dir /input --work-dir /app/work --output-dir /app/output
python3 -B "$PKG/scripts/deck_surgeon_cli.py" verify --pptx /app/output/draft.pptx --work-dir /app/work
python3 -B "$PKG/scripts/deck_surgeon_cli.py" render --pptx /app/output/draft.pptx --work-dir /app/work
python3 -B "$PKG/scripts/deck_surgeon_cli.py" diff --before /app/work/versions/v0.pptx --after /app/output/draft.pptx --out /app/work/diff.json
```

## 三、最小 JSON 操作骨架（写入 `/app/work/ops.json`）

```json
{
  "ea_font": "Noto Sans CJK SC",
  "operations": [
    {"op": "replace_text", "slide": 1, "old": "Pervoskite PV-007", "new": "Perovskite PV-007 钙钛矿薄膜"},
    {"op": "replace_text", "slide": 2, "shape_index": 0, "paragraph_index": 0, "new": "不传 old 可直接整段替换或扩写标题"},
    {"op": "edit_table_cell", "slide": 2, "table_index": 0, "row": 1, "col": 2, "new": "24.6%"},
    {"op": "update_chart", "slide": 3, "chart_index": 0,
     "categories": ["300K", "350K", "380K", "Delta"],
     "series": [{"name": "PCE (%)", "values": [19.6, 22.0, 24.6, -1.4]}]},
    {"op": "swap_picture", "slide": 4, "picture_index": 0, "image_path": "new_jv.png"},
    {"op": "insert_slide", "title": "新增结论页", "body": "380 K 退火显著降低界面非辐射复合。"},
    {"op": "reorder_slides", "new_order": [1, 2, 3, 5, 4]}
  ]
}
```

## 四、手术刀原位保真与防崩护栏

- **跨 Run 改字与 `<a:fld>` 保护**：
  - 跨 `<a:r>` 节点原位改字完整保留 `<a:rPr>` 粗体、字色与超链接（`<a:hlinkClick>`），中文自动补写 `<a:ea typeface="..."/>`。
  - 严格跳过动态页码域 `<a:fld>`；修改页强制写入 `<a:noAutofit/>` 零 AutoFit；封面严禁出现内部 `case_id`。
- **图表三方同步与版本快照**：
  - `update_chart` 同步更新图表 XML 缓存、内嵌 `.xlsx` 工作簿与负值安全属性 `invertIfNegative="0"`/`autoZero`。
  - 自动保存 `versions/v0..vK.pptx`、输出 `change_log.md`、`content_map.json`、`slide_diff.json` 与 `reproduce.py`。
  - 未改动页原始 XML 与母版/版式/主题 `.xml`+`.rels` 锁定 SHA-256，二次重开验真失败即逐字节回退。
- **三大防崩陷阱**：
  - `swap_picture` 自动执行 `reset_crop` 清空旧裁切框，防止换图错位剪切。
  - `replace_text` 的 `old` 参数可选，支持整段替换与内容扩写；空操作表直接返回 `unchanged_verified`（退出码 `0`）。

## 五、故障与降级对照表

| 故障现象 | 判定类型 | 恢复动作 |
| --- | --- | --- |
| `untouched_slide_xml_modified` / `frozen_template_part_modified` | 硬失败 (`exit 2`, 自动回退) | 已逐字节回退 `v0`，核查仅改动目标页后重跑 |
| `replace_text_target_not_found` / `slide_autofit_forbidden` | 硬失败 (`exit 2`) | 先跑 `inspect` 核对原文本与 `shape_index` |
| `libreoffice_unavailable_keeping_editable_pptx` | 软告警 (`warnings[]`) | 保留可编辑 PPTX 与 OOXML 二次重开核验，绝不伪造 PDF |

详见 [methodology.md](notes/methodology.md) 与 [contracts_recovery.md](notes/contracts_recovery.md)。
