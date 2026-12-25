# `pv-label-refine` 作品说明

## 一、好任务

科研投稿与答辩返修中，光伏薄膜与光电表征图（如钙钛矿器件 `J-V` 曲线、`EQE` 光谱、退火温区 `PCE (%)` 演变图）频繁面临“只改图内文字、绝不破坏原图数据曲线与配色”的精细排版需求：既包括局部拼写修正（如 `Pervoskite` → `Perovskite`）、中文报告所需的术语表 100% 翻译与中英双语标注，也涉及横版宽图（`W/H >= 1.8`）细密科学公式上下标保真（`mA/cm²`、`CO₂`、`μm`、`cm⁻³`）以及长标题均衡两行换行叠加旧草稿水印 0 残影擦除。

该任务的核心工程挑战集中在四个方面：其一，先前的单通道流程存在“未审先要像素框”的鸡生蛋死锁，且单轮审计直接往 `/app/output/` 写入 `partial` 容易污染交付目录；其二，中文提问（特别是含“不要翻译成中文”等否定句）下模型极易误将英文科研图擅自汉化，或在中译时对中文译文误报英文限定语缺失；其三，宽幅横图全图原生编辑易把细小上下标糊成普通字符，而直接推倒重绘又会回退其他已通过标签；其四，嵌套 `output_contract` 与无 VLM/OCR 环境若缺少统一契约解析与诚实降级通道，极易导致交付失败或过度降级。

## 二、好作品与已知边界

`pv-label-refine` 采用 `scripts/label_refine_cli.py`（薄 CLI）+ `lib/`（4 个高内聚模块）架构，重构为完整的**双路由无死锁闭环**：

1. **零框探底与四场景分治提示词（`lib/probe_and_plan.py`）**：`inspect` 恒返回 `exit 0`，并行扫描 `/app/environment/resources.yaml`、`/input/environment/resources.yaml`、`inbox/environment/resources.yaml`、`capability_scope.json`、`terms.json`/`terms.csv`、`font_rules.json` 与 `task.md`，零像素框直接产出 `inspect_digest.md`、`plan.starter.json` 与 `locked_prompt.txt`。语言锁支持否定句识别，目标为 `en` 时编译纯英文 Prompt 零汉字泄露；EN→ZH 翻译采用编号全量术语清单且仅检数值/单位限定语，杜绝误报 `qualifier_dropped`；宽幅横图（`W/H >= 1.8`）自动注入逐字符拼写引导；支持按失败项生成最多 3 轮定向返修 `repair-prompt`。
2. **双路由图像编辑支撑、无副作用审计与微修补刀（`lib/image_audit.py` + `lib/pil_patch.py`）**：除全图原生修图与纯矢量 SVG `<text>` 通道外，新增 `0–1000` 坐标网格（`grid`）+ 高分局部裁切（`crop`）+ 线性羽化回贴（`composite`）路由，面向 1–5 处局部/宽图公式锁死框外像素；`audit-only` 严格零副作用（绝不触碰 `/app/output/`），输出 64×64 非编辑区 `grid_corr >= 0.88`、`color_cos >= 0.95`、`<=5%` 等比缩放容差、2px 边墨裁切检测、`diff_heatmap.png`、`2×2` 切片及 `3× BEFORE|AFTER|DIFF` 三联放大条；新增 `lib/pil_patch.py`（`patch`）面向终图纯色底单点残影或单标签微修，绝不覆盖既有合格修改。
3. **嵌套契约、洁净 3 文件交付与开放字段防线（`lib/contract_io.py`）**：原生解析嵌套 `output_contract`（默认 `figure.png` + `labels_check.json` + `result.json` 三文件洁净落盘，草稿/切片/热图/报告/复现脚本统一留存 `/app/work/`），支持单步 `--native-edit <图> --observations <读回.json>` 与无 VLM 环境 `--text-only`（写 `visual_verified: false` + `UNVERIFIABLE_BITMAP_OCR` 并以 `completed` + `exit 0` 诚实交付），同时提供 `--finalize-values` 原子叠加自定义顶层契约字段，严禁静默跳过未提供必填字段。

**已知边界**：（1）在无视觉读图能力下使用 `--text-only` 仅保证结构、色彩、边墨与契约完整性，无法直接验证位图字符语义，已通过 `visual_verified: false` 透明披露；（2）缺失 Pillow 回退至纯标准库 PNG 模式时不支持 JPEG 解码与 `pil_patch` 字符绘制。

## 三、好效果

> **声明**：以上及下表全部为离线自建光伏合成样例与护栏对抗探针的实测结果，非官方隐藏案分。

在 Python 3.14 离线环境下依次执行 `python3 -B sandbox/try_offline.py`、`python3 -B sandbox/adversarial_probes.py`（离线合成护栏探针，非官方分数）与 `python3 -B -m unittest discover -s tests -v`，结果 **13/13 单元测试全通过（0 失败、0 跳过）**，**6/6 对抗探针全通过**，双通道沙盒演示退出码 `0` 且 `/app/output/` 严格仅含 3 个洁净合同文件、包内 0 残留。

| 离线合成测试 / 对抗探针 | 对应机制 | 实测观测结果 | 判定 |
| --- | --- | --- | --- |
| 含否定句中文提问锁纯英文 Prompt（探针 1） | `detect_target_language` | 识别“不要翻译成中文”，输出零汉字纯英文提示词 | 通过 |
| EN→ZH 100% 术语与漏译拦截（探针 2） | `compile_edit_plan` | 中文译文零误报 `qualifier_dropped`，缺 1 术语拦截 | 通过/拦截 |
| 宽幅横图（AR=2.25）拼写引导+局部回贴（探针 3） | `grid`/`crop`/`composite` | 触发逐符拼写引导，羽化回贴保持 `720×320` 原画幅 | 通过 |
| `audit-only` 拦整图重画且不污染 `output`（探针 4） | `audit_raster_candidate` | `exit 2` 拦截重画，`output/` 未被创建或写入 `partial` | 拦截 |
| 终图外科微修去除单点擦除残影（探针 5） | `lib/pil_patch.py` | 残影框还原纯白底，框外曲线边框像素零损伤 | 通过 |
| `--text-only` 与开放契约 `--finalize-values`（探针 6） | `deliver_outputs` | 缺自定义字段 `exit 2` 阻断；补齐后覆写 `completed` | 拦截/通过 |
| 嵌套契约洁净 3 文件 + 5% 漂移软告警 + 返修单测 | `tests/` 13 项套件 | `all_present=true`，`repair-prompt` 生成 r2 提示词 | 13/13 通过 |
