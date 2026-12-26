# Slide Revision Kit 提交说明

## 好任务
临床试验汇报文稿在定稿前通常需要历经多轮文字措辞修订、表格数据订正、原生图表与内嵌工作簿同步更新、讲稿补充及页面增删重排。本技能确保每一轮修改精准落位、不惊动无关版式与母版，并留下完整可回放的修订谱系。

## 好作品
- 修订主程 [revise.py](revise.py) 支持 `text`/`cell`/`chart`/`sync`/`notes`/`reorder`/`delete` 多轮次操作，也支持在无源稿时按 `compose` 规范生成含原生三线表与联动图表的新简报。
- 每次构建归档带编号历史稿件、`change_log.md`、`content_map.json` 与 `evidence_map.json`，独立核验图表缓存与内嵌 `.xlsx` 单元格一致、母版哈希未漂移及 WCAG 4.5:1 对比度。
- 契约与回执层 [_delivery.py](_delivery.py) 原生支持 `inspect` / `build` / `verify`、`--finalize-values` 补值及独立 `reproduce.py`/`reproduce.sh` 重放套件。

## 好效果
- 洁净室 `45/45` 单元测试与 `6/6` 守卫探针全部通过，端到端实测修订、独立验证与标准回执（`completed`、`contract_valid=true`）一次过关。
- 可选 LibreOffice/PyMuPDF 渲染缺席时优雅降级并显式披露预警，绝不伪造视觉核验结论。
