# 片场管家（Set Butler）

把一部 AI 电影当成一个能跨天推进的项目来管：**拆镜 → 镜头台账 → 导出剪辑表**。

- 把剧本 / 大纲 / 一场戏拆成标准分镜表（镜号、景别、运镜、时长、画面、对白、音效、转场）
- 跨会话记录每个镜头的状态（待生成 → 待审 → 已通过 / 需重抽 / 暂弃）与采用的成片素材
- 按角色或场景筛镜头、检查全片角色名 / 场景名写法是否统一
- 一键导出剪辑时间线表（含入点 / 出点时间码）和完整分镜表，支持 Markdown 与 CSV
- 删镜、整场重拆不会直接丢镜头：原件归档到项目旁的 `removed-shots.json`，可 `shots restore` 找回；另有写前快照可 `undo` 回退；整个项目可导出成一个 JSON 文件迁移或备份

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

# 4. 筛选：按场、状态、角色、场景
python <shotctl> shots list --scene 1 --char 沈默 --brief
python <shotctl> shots list --loc 老屋堂屋 --brief

# 5. 改镜 / 加镜
python <shotctl> shot set S01-03 --dur 4.5 --camera 缓推 --dialogue "沈默：……"
python <shotctl> shot add --scene 2 --size 近景 --dur 3 --action "……"

# 6. 移出镜头（归档，不真删）、找回、撤销、重排镜号
python <shotctl> shot del S01-03 --yes                 # 移出镜头表，原件存入 removed-shots.json
python <shotctl> shots removed                         # 查看归档里有哪些镜头
python <shotctl> shots restore S01-03                  # 从归档恢复（原镜号被占则自动挂到该场末尾）
python <shotctl> undo                                  # 反悔：撤回上一步（最多 10 步）
python <shotctl> shots renumber --scene 1 --dry-run    # 删镜后补回连续镜号，先看映射
python <shotctl> shots renumber --scene 1

# 7. 推进状态、登记成片素材
python <shotctl> status S02-01 已通过 --asset "finals/S02-01_take3.mp4"
python <shotctl> status S02-03 暂弃

# 8. 检查与导出
python <shotctl> check
python <shotctl> export timeline --out "剪辑表.md"
python <shotctl> export timeline --out "粗剪表.csv" --only-approved
python <shotctl> export board --out "分镜表.md"

# 9. 备份 / 迁移整个项目
python <shotctl> project export --out "归途-项目.json"
python <shotctl> project import "归途-项目.json" --name "归途" --slug guitu-copy
```

> 拆镜 JSON（`shots import`）里只写画面内容；写了 `status` / `asset` 会被忽略并提示，状态与素材一律在出片后用 `status` 登记。

## 数据放在哪

- 项目文件：`~/.shotctl/projects/<slug>/project.json`（`init --dir <父目录>` 可改到指定目录的 `<slug>/project.json`）
- 归档：项目文件旁的 `removed-shots.json`，`shot del` 和 `shots import --replace-scene` 移出的镜头原件存这里，可 `shots removed` 查看、`shots restore <镜号>` 恢复
- 快照：项目目录下 `.history/`，每次写操作前自动保存旧版本（连同归档文件），保留最近 10 份，`undo` 用
- 项目索引与当前项目：`~/.shotctl/registry.json`
- 环境变量 `SHOTCTL_HOME` 可整体替换 `~/.shotctl`；`SHOTCTL_PROJECT` 可指定默认项目。
- 多个项目用 `list` 查看、`use <slug>` 切换，或在任意命令后加 `--project <slug>`。

## `check` 会检查什么

- 超长镜头（> 10 秒）、过短镜头（< 1 秒）、缺少画面内容、镜号重复
- 状态是「已通过」或「待审」却没登记素材
- 跨镜一致性：角色名 / 场景名疑似有两种写法（如「沈默」和「沈默（男主）」、「堂屋」和「老屋堂屋」）；对白说话人不在本镜 `chars` 里（画外音请用「画外」）

这些只是提醒，不会自动改数据。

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
