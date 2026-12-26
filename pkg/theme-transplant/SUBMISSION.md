# Theme Transplant 提交说明

## 好任务
临床生物测定报告在不同评审或会议模板间迁移时，既要严格保护目标模板的母版、版式、主题与固定品牌避让区（`keep_out`），又要完整保留每张源幻灯片中的可编辑文本、三线表、原生图表工作簿、图片比例与演讲备注。

## 好作品
- 迁移主控 [transplant.py](transplant.py) 自动识别目标 POTX/PPTX 模板与源稿角色，支持自定义 `keep_out` 禁区与无 `python-pptx` 环境下的标准库 OOXML 回退适配。
- 迁移后自动清除空占位符并校验标题居中折行（14–28 pt）、图片畸变 ≤ 2%、透明表元与文本 WCAG 4.5:1 对比度、负值轴 `LOW` 刻度避让以及图表缓存/Excel 同源性。
- 配合 [_delivery.py](_delivery.py) 完成只读 `inspect`、全量 `build`、独立重开 `verify` 及 `--finalize-values` 契约补值，输出 `adapted.pptx`、`speaker_notes.md`、`evidence_map.json` 与 `reproduce.py`。

## 好效果
- 全套 `40/40` 洁净室单元测试与 `6/6` 故障守卫探针全部通过，覆盖母版锁字节对比、图像失真拦截与契约重放校验。
- 端到端实测在独立 `/app` 环境下零报错交付 `completed`、`contract_valid=true` 标准回执。
