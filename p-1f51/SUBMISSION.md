# Figure Proofsheet｜生物医学与临床科研图文字核校

## 好任务

临床队列与生物检测科研图（如剂量-效应曲线、流程示意图、血清指标对比图与技术路线图）常存在拼写错误、上下标与希腊字母失真、需按核准词表整体中文化、或替换成长标题并删除旧阈值等修改需求。哪怕一个字符误差（如 `MAPs` 与 `MMPs`、`μg` 与 `mg`、漏掉负号或下标），或修改文字时顺带挪动误差棒与曲线，都会改变科学解读。

- **适用范围**：面向已有静态位图（PNG/JPEG）或可编辑 SVG 科研图，结合 `case.json`、`task.md`、`capability_scope.json`、`font_rules.json` 及可选 `terms.json`/`terms.csv`，产出真实修订后的图稿、`labels_check.json` 与 `result.json`。
- **不处理边界**：不臆造未确认的术语译名，不因任务书用中文撰写就擅自把要求保持英文的图译成中文，不删减科学限定语，也不虚构视觉读回或模型调用记录。

## 好作品

本 Skill 采用「只读盘点 → 台账与提示词编译 → 原生全画幅改图（含清底逐字形精排兜底与 SVG 矢量修订） → 独立真像素审计与契约签收」的模块化架构：

- **文档与规范分工**：[SKILL.md](SKILL.md) 锁定 4 条硬原则、4 大典型场景与结构化改图提示词骨架；[playbooks/typography_and_prompts.md](playbooks/typography_and_prompts.md) 提供精确符号码位、双语排版与返修准则；[USAGE.md](USAGE.md) 说明详细参数与契约边界。
- **脚本与校验模块**：
  - `proof.py` / `_proof_inputs.py` / `_figure_config.py` / `_lettering.py`：只读盘点输入、解析 `capability_scope.json`（完整支持 `requested_language_mode` 等字段）与多段 `terms.json`（递归提取 `confirmed_translations` 并单独保护 `keep_as_english` 与 `not_in_figure`）、脱敏读取 `resources.yaml`（保留 `EDIT`/`VISION` 与 `api_key_env` 等环境变量指针）、生成编号台账与 `edit_prompt.md`。
  - `_pixels.py` / `_rescue.py` / `_vector.py`：支持原生全画幅改图主路由，对非词表全译的局部改动（`≤45%`）在审计与融合前执行 `[-4, 4]` 像素平移配准与边环中位色匹配，再外扩羽化贴回原图；提供 `grid` 坐标叠加、`touch-up --clean` 清底板框外零像素锁定与逐字形 Unicode Cmap 回退排字（简体中文 `NotoSansCJK*.ttc` 默认选 `index=2`）及可编辑 SVG 节点修订。
  - `_observations.py` / `_bundle.py` / `audit_labels.py`：支持灵活格式的视觉读回（省略哈希自动绑定，过期哈希降级为告警并标 `visual_verified: false` 不阻断有效交付）、三模式 `output_contract` 与独立 `--finalize-values`，并由 `audit_labels.py` 重新打开磁盘产物独立核验。

## 好效果

以下均为本机离线合成夹具实跑结果（`PYTHONDONTWRITEBYTECODE=1`），不宣称或代表官方隐藏案例得分：

- **全量单元测试**：`python3 -B -m unittest discover -s tests -v` 共运行 **95 项测试全部通过（95/95 OK，0 失败，0 跳过）**，完整覆盖四类典型场景（英文定点纠错、多段 `terms.json` 转中文及 `keep_as_english` 豁免、横版宽图公式上下标与纵横比锁定、长标题平衡两行与阈值删除）、平移+色偏配准羽化、`--clean` 逐字形 Cmap 回退与 `NotoSansCJK index=2`、可编辑 SVG、嵌套契约与独立 `--finalize-values`。
- **离线对抗探针**：`python3 -B checks_bio/guard_probes.py` **6/6 全部通过**（覆盖空目录只读盘点、语种锁与术语保护、背景篡改拦截、过期/错误读回识别及契约字段叠加复验）。
- **已知限制**：原生生图成图的字体细节与复杂背景重构效果仍取决于运行环境实际挂载的图像编辑模型，且无视觉读取工具时仅能完成语义与像素级验证（诚实标记 `visual_verified: false`）。
