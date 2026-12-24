# `pv-label-refine` 总览

面向光伏薄膜与光电材料表征场景的科研图文字修正与中英双语排版 Skill 包。以原生图像编辑为主路径（矢量 SVG 走 `<text>` 原位编辑通道），结合 64×64 非编辑区结构色彩审计与 3× 局部放大独立实读，兼顾高通过率与防误杀。

## 目录结构

- `SKILL.md`：核心执行手册、四场景 JSON 骨架与 64 轮 / 900 秒节奏。
- `OVERVIEW.md`：本安装、结构与命令说明。
- `SUBMISSION.md`：任务定位、能力边界与离线合成样例测试记录。
- `LICENSE.txt`：MIT 许可协议。
- `notes/methodology.md`：四场景提示词编译、64×64 结构审计与科学符号匹配规则。
- `notes/contracts_recovery.md`：动态 `output_contract`、`allowed_files` 白名单与故障恢复矩阵。
- `scripts/label_refine_cli.py`：薄 CLI 入口（`inspect` / `plan` / `svg-edit` / `audit`）。
- `lib/probe_and_plan.py`：输入探测、语言锁定、术语全覆盖校验、限定语保护与两行均衡换行。
- `lib/image_audit.py`：Pillow / 纯标准库 PNG 加载、RGBA 白底合成、5% 容差缩放、64×64 `grid_corr` & `color_cos`、3× 对比裁切与 SVG `<text>` 编辑。
- `lib/contract_io.py`：安全 Unicode 折叠（严守上下标）、`labels_check.json` 核验、报告与 `reproduce.py` 输出。
- `sandbox/try_offline.py` & `sandbox/sample_plan.json`：零残留离线全链路演示脚本与光伏样例配置。
- `tests/`：单元测试与故障注入测试套件。

## 安装与依赖

- Python 3.9+（仅依赖标准库即可运行全部核心链路）。
- 可选增强库：`Pillow`（处理 JPEG/RGBA/索引图/灰度图与双线性重采样，缺失时自动回退至纯标准库 PNG 编解码器）、`PyYAML`（解析 `resources.yaml`，缺失时使用内置子集解析器）。

## 快速上手

```sh
python3 -B scripts/label_refine_cli.py --help
python3 -B sandbox/try_offline.py
python3 -B -m unittest discover -s tests -v
```

## 命令与退出码表

| 子命令 | 核心作用 | 退出码 `0` | 退出码 `2` |
| --- | --- | --- | --- |
| `inspect` | 探测原图尺寸、调色板与配置文件 | 探测完成并写入 `inspect.json` | 缺失原图或不可读 |
| `plan` | 编译语言锁定的编辑计划与提示词 | 计划通过术语与限定语校验 | 空编辑表、删限定语或术语漏译 |
| `svg-edit` | SVG 纯矢量 `<text>` 原位改字/擦除 | 全部目标 `<text>` 精准完成 | 未定位到源文本节点 |
| `audit` | 64×64 审计、3× 裁切、实读核验与交付 | 全部硬校验通过（`completed`） | 结构/色彩/标签/契约硬失败（`partial`） |
