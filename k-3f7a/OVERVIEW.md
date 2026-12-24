# `pv-series-unify` 总览

面向光伏薄膜与光电表征系列图的素材复用与风格统一 Skill 包。支持三通道工作流（Path A 原位无损统一、Path B 拓扑新建可编辑矢量图、Path C 缺图需求单与回填）及不可变样式/素材锁继承。

## 目录结构

- `SKILL.md`：核心执行手册、Path B 拓扑 JSON 骨架与 64 轮 / 900 秒节奏。
- `OVERVIEW.md`：本安装、结构与命令说明。
- `SUBMISSION.md`：任务定位、能力边界与离线合成样例测试记录。
- `LICENSE.txt`：MIT 许可协议。
- `notes/methodology.md`：CSS 展平、148 命名色、不透明度合成、`<symbol>` 文本回溯绑定与三通道算法说明。
- `notes/contracts_recovery.md`：扁平/嵌套合同路径、不可变锁校验与硬/软告警分层规范。
- `scripts/series_unify_cli.py`：薄 CLI 入口（`inspect` / `draft` / `apply` / `verify`）。
- `lib/css_and_colors.py`：148 CSS 命名色、`hsl()`/`rgb()`/`:root` `var()`、`<style>` 展平剥离、层级不透明度计算与跨 `<tspan>` 最长优先单遍术语替换。
- `lib/svg_engine.py`：递归探测分离图标与主图、Path A/B/C 执行引擎与 SHA-256 不可变继承锁。
- `lib/verify_and_report.py`：断链 `<use>` / 跑色 / `required_counts` / 标签保真审计、可选 PNG 预览与合同交付。
- `sandbox/try_offline.py` & `sandbox/sample_compose.json`：零残留离线全链路演示脚本与光伏拓扑配置。
- `tests/`：单元测试与故障注入测试套件。

## 安装与依赖

- Python 3.9+（纯标准库即可完成全部矢量解析、CSS 展平、拓扑构图与审计）。
- 可选增强库：`resvg_py` 或 `cairosvg`（仅用于可选 PNG 预览渲染；缺失且合同未强求 PNG 时仅记录 `warnings[]` 不阻断）。

## 快速上手

```sh
python3 -B scripts/series_unify_cli.py --help
python3 -B sandbox/try_offline.py
python3 -B -m unittest discover -s tests -v
```

## 命令与退出码表

| 子命令 | 核心作用 | 退出码 `0` | 退出码 `2` |
| --- | --- | --- | --- |
| `inspect` | 递归发现样式、素材、术语、图标与系列主图 | 探测成功并写入 `inspect.json` | 输入不可读 |
| `draft` | 汇总 Path A/B/C 计划、继承锁定配置、生成缺图需求单 | 计划生成完成 | 继承锁缺失或 SHA-256 校验失败 |
| `apply` | 生成统一/新建/回填 SVG 写入目标路径 | 全部图件生成完成 | 仍有未回填的必交缺失图 |
| `verify` | 审计系列 SVG 并输出 `locked_*.json`、`report.md`、`result.json` | 全部硬校验通过（`completed`） | 存在断链/跑色/计数不符/缺图（`partial`） |
