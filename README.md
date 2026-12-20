# 片场管家（Set Butler）

把一部 AI 电影当成一个能跨天推进的项目来管：**拆镜 → 镜头台账 → 导出剪辑表**。

- 把剧本 / 大纲 / 一场戏拆成标准分镜表（镜号、景别、运镜、时长、画面、对白、音效、转场）
- 跨会话记录每个镜头的状态（待生成 → 待审 → 已通过 / 需重抽 / 暂弃）与采用的成片素材
- 一键导出剪辑时间线表（含入点 / 出点时间码）和完整分镜表，支持 Markdown 与 CSV

插件刻意保持精简：不写提示词、不调用生成工具、不联网、无连接器、不需要授权。

## 包含内容

```
set-butler/
├── .codebuddy-plugin/plugin.json          插件清单
├── ai.workbuddy/assets/icon.svg           场记板图标
├── skills/set-butler/
│   ├── SKILL.md                           技能说明（工作流与铁律）
│   ├── references/breakdown-guide.md      拆镜规范：时长标准、字段、词表、示例
│   └── scripts/shotctl.py                 本地命令行工具（仅用 Python 标准库）
└── README.md
```

## 环境要求

- Python 3.8 及以上（Windows / macOS / Linux 均可），无第三方依赖。
- 技能里用 `python` 调用；系统只有 `python3` 时改用 `python3`。

## 快速开始

以下 `<shotctl>` 指 `skills/set-butler/scripts/shotctl.py` 的完整路径。

```bash
# 1. 立项（默认 2.39:1 宽银幕 / 24 fps / 院线真人电影）
python <shotctl> init "归途" --desc "一句话梗概" --style "低饱和、胶片颗粒、自然光"

# 2. 把拆好的某场镜头写成 JSON，再导入
python <shotctl> shots import --file "scene1.json" --scene 1
python <shotctl> shots import --file "scene1_v2.json" --scene 1 --replace-scene   # 整场重拆

# 3. 看台账
python <shotctl> info
python <shotctl> shots list --scene 1 --brief
python <shotctl> shots list --pending --brief

# 4. 改镜 / 加镜
python <shotctl> shot set S01-03 --dur 4.5 --camera 缓推 --dialogue "沈默：……"
python <shotctl> shot add --scene 2 --size 近景 --dur 3 --action "……"

# 5. 推进状态、登记成片素材
python <shotctl> status S02-01 已通过 --asset "finals/S02-01_take3.mp4"
python <shotctl> status S02-03 暂弃

# 6. 检查与导出
python <shotctl> check
python <shotctl> export timeline --out "剪辑表.md"
python <shotctl> export timeline --out "粗剪表.csv" --only-approved
python <shotctl> export board --out "分镜表.md"
```

## 数据放在哪

- 项目文件：`~/.shotctl/projects/<slug>/project.json`（`init --dir <父目录>` 可改到指定目录的 `<slug>/project.json`）
- 项目索引与当前项目：`~/.shotctl/registry.json`
- 环境变量 `SHOTCTL_HOME` 可整体替换 `~/.shotctl`；`SHOTCTL_PROJECT` 可指定默认项目。
- 多个项目用 `list` 查看、`use <slug>` 切换，或在任意命令后加 `--project <slug>`。

## 状态说明

| 状态 | 含义 | 剪辑表 timeline |
|---|---|---|
| 待生成 | 还没出片（默认） | 包含 |
| 待审 | 有素材待审看 | 包含 |
| 已通过 | 成片素材定稿 | 包含；`--only-approved` 时只含这些 |
| 需重抽 | 抽废了要重出 | 包含 |
| 暂弃 | 这场这镜不要了 | 默认跳过，`--include-discarded` 才含 |

## 修改插件

直接告诉助手要改什么（如增删字段、改导出列）。修改后需重新校验与注册；版本号要提升才会生效。
