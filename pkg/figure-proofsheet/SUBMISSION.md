# Figure Proofsheet｜生物医学与临床科研图文字核校

## 好任务

临床队列与生物检测科研图（如剂量-效应曲线、流程示意图、血清指标对比图与技术路线图）常存在拼写错误、上下标与希腊字母失真、需按核准词表整体中文化、或替换成长标题并删除旧阈值等修改需求。哪怕一个字符误差（如 `IL-6` 与 `IL-8`、`μg` 与 `mg`、漏掉负号或下标），或修改文字时顺带挪动误差棒与曲线，都会改变科学解读。

- **适用范围**：面向已有静态位图（PNG/JPEG）或可编辑 SVG 科研图，结合 `case.json`、`task.md`、`capability_scope.json`、`font_rules.json` 及可选 `terms.json`/`terms.csv`，产出真实修订后的图稿、`labels_check.json` 与 `result.json`。
- **不处理边界**：不臆造未确认的术语译名，不因任务书用中文撰写就擅自把要求保持英文的图译成中文，不删减科学限定语，也不虚构视觉读回或模型调用记录。

## 好作品

本 Skill 采用「只读盘点 → 台账与提示词编译 → 原生全画幅改图（含清底逐字形精排兜底与 SVG 矢量修订） → 独立真像素审计与契约签收」的模块化架构：

- **文档与规范分工**：[SKILL.md](SKILL.md) 说明 64 请求 / 900 秒的预算分配、4 大典型场景与全画幅直改提示词；[playbooks/typography_and_prompts.md](playbooks/typography_and_prompts.md) 提供精确符号码位、双语排版与返修准则；[USAGE.md](USAGE.md) 说明详细参数与契约边界。
- **脚本与校验模块**：
  - `proof.py` / `_proof_inputs.py` / `_figure_config.py` / `_lettering.py`：只读盘点输入、解析 `capability_scope.json`（完整支持 `requested_language_mode` 等字段）与多段 `terms.json`（递归提取 `confirmed_translations` 并单独保护 `keep_as_english` 与 `not_in_figure`）、脱敏读取 `resources.yaml`（保留 `EDIT`/`VISION` 与 `api_key_env` 等环境变量指针）、生成编号台账与 `edit_prompt.md`。
  - `_pixels.py` / `_rescue.py` / `_vector.py`：支持原生全画幅改图主路由，默认保留直改全画幅。仅显式启用 `local_composite: true` 且权限允许时，对非词表全译的局部改动（`≤45%`）在审计与融合前执行 `[-4, 4]` 像素平移配准与边环中位色匹配，再外扩羽化贴回原图；提供 `grid` 坐标叠加、`touch-up --clean` 清底板框外零像素锁定与逐字形 Unicode Cmap 回退排字（简体中文 `NotoSansCJK*.ttc` 默认选 `index=2`）及可编辑 SVG 节点修订。
  - `_observations.py` / `_bundle.py` / `audit_labels.py`：支持灵活格式的视觉读回（省略哈希自动绑定，仅接受最终交付图的哈希。过期读回、未确认标签或像素阻断缺陷记为 `needs_review`，合同完整仍以 0 退出）、空白模板 `readback_template.json`、三种 `output_contract` 写法与独立 `--finalize-values`。独立审计重算最终图缺陷、逐项核对 3× 条图，并复核原始状态。
  - `_m3.py` 保留核验结论。光栅图仅在全部标签、视觉读回均通过且无阻断缺陷时为 `completed`。缺读、错读、过期、仅文本核验或像素阻断缺陷为 `needs_review`。两者合同有效时均完整发布并以 0 退出。可编辑 SVG 按 XML 序列化精确核验。

## 好效果

以下均为本机离线合成夹具实跑结果（`PYTHONDONTWRITEBYTECODE=1`），不宣称或代表官方隐藏案例得分：

- **全量单元测试** `python3 -B -m unittest discover -s tests -v` 共 **123/123 通过，0 失败，0 错误，0 跳过**。覆盖只读盘点、语种与科学限定词、定点覆写、清底取色、可编辑 SVG、合同补值、独立复核和证据重放。
- **临床故障注入** `tests/test_bio_fault_injection.py` 覆盖 5 类故障，包括同词错改、流程图漏译或硬画缺席词、宽图负指数退化、阈值残墨或白块断线、箭头移位。另测整幅抖动叠加噪声和偏色、深红墨色采样、拼合前旧哈希。`tests/test_pixel_boundaries.py` 验证精确连通像素计数、等比例网格和灰纸防误报。
- **离线对抗探针** `python3 -B checks_bio/guard_probes.py` **7/7 通过**。覆盖空目录盘点、必填字段缺失、错误类型、补值与幂等发布、篡改报告、改动输入和无视觉读回时的状态保真。
- **离线演练** `python3 -B dryrun/run_dryrun.py` **PASS**。在两个整图重采样版本上重跑读回、合同和磁盘审计。
- **适用范围** 以上均为本地合成夹具。实际字形和背景重建质量取决于挂载的编辑模型。缺少视觉读回时文字只记录真实 OCR 读数，未观测项保留空值。
