# `pv-series-unify` 总览

面向光伏薄膜与光电材料表征系列图的矢量素材复用与风格统一 Skill 包。支持只读探底（含 `resources.yaml` 扫描与摘要/起步配置生成）、显式 `--spec`/`--plan` 最高优先级覆盖、三通道统一（Path A 无损统一 / Path B 拓扑新建 / Path C 缺图回填）、不可变 SHA-256 样式继承及硬/软分级核验。

## 目录结构

- `SKILL.md`：四步执行手册、Path B/C 骨架、硬/软分离表与 64 轮/900 秒节奏。
- `OVERVIEW.md`：本安装、结构与命令说明。
- `SUBMISSION.md`：任务定位、能力边界与离线合成样例及对抗探针实测记录。
- `LICENSE.txt`：MIT 许可协议。
- `notes/methodology.md`：CSS 展开、透明度合成、回溯素材绑定、三通道与不可变继承规范。
- `notes/contracts_recovery.md`：扁平与嵌套路径契约、`--finalize-values`、白名单隔离与故障恢复。
- `scripts/series_unify_cli.py`：薄 CLI 入口（`inspect` / `draft` / `apply` / `verify`）。
- `lib/css_and_colors.py`：148 CSS 命名色、`hsl()`/`rgb()`/`var()` 解析、`<style>` 剥离、层级透明度与跨 `<tspan>` 术语替换。
- `lib/svg_engine.py`：递归发现（含 `resources.yaml`）、`series_digest.md`/`series.starter.json`、显式 `--spec` 合并、Path A/B/C 与 SHA-256 继承。
- `lib/verify_and_report.py`：硬阻断 vs 软告警分级审计、可选 PNG 预览、开放契约 `--finalize-values` 交付与 `reproduce.py`。
- `sandbox/try_offline.py` & `sandbox/sample_compose.json`：零残留离线全链路演示脚本与光伏拓扑配置。
- `sandbox/adversarial_probes.py`：6 项离线对抗故障注入探针（合成护栏验证，非官方分数）。
- `tests/`：单元测试与故障注入测试套件。

## 安装与依赖

- Python 3.9+（核心 SVG 引擎与核验器 100% 仅依赖标准库）。
- 可选增强库：`resvg_py`、`cairosvg`（生成可选 PNG 预览；缺失时记 `warnings[]` 不降级）、`PyYAML`（解析 `resources.yaml`）。

## 快速上手

```sh
python3 -B scripts/series_unify_cli.py --help
python3 -B sandbox/try_offline.py
python3 -B sandbox/adversarial_probes.py
python3 -B -m unittest discover -s tests -v
```

> 注：`sandbox/adversarial_probes.py` 为离线合成护栏探针，验证本地脚本防线，不代表官方评测分数。

## 命令与退出码表

| 子命令 | 核心作用 | 退出码 `0` | 退出码 `2` |
| --- | --- | --- | --- |
| `inspect` | 只读扫 `/input` 与 `resources.yaml`，写出 `series_digest.md`、`series.starter.json` | 恒返回 `0` | — |
| `draft` | 合并显式 `--spec`/`--plan` 或 `--inherit-from`，生成 `plan.json` 与缺图需求单 | 计划就绪 | 继承锁文件 SHA-256 校验失败 |
| `apply` | 执行 Path A 统一、Path B 拓扑新建与 Path C 回填 | 全部必交图已生成 | 存在未回填必交缺图 |
| `verify` | 硬阻断 vs 软告警审计、叠加 `--finalize-values` 并写入 `result.json` | 硬校验与契约全通过 | 断链/跑色/计数错/丢标签/缺契约字段 |
