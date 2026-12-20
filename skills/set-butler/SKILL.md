---
name: set-butler
description: 片场管家：把剧本/大纲拆成标准分镜表并把镜头当台账管理时使用。典型说法：“把这场戏拆成镜头”“帮我拆镜 / 做分镜表”“新建一个电影项目”“登记一下第 12 镜的状态”“S02-03 已通过，素材是 xxx”“导出剪辑表 / 时间线表 / 分镜表”“第 1 场重拆一下”“现在拍到哪了 / 还有哪些镜头没通过”。纯本地运行，不联网、不需要授权。
---

# 片场管家（set-butler）

把一部 AI 电影当成一个能跨天推进的项目来管：**拆镜 → 镜头台账 → 导出剪辑表**。不写提示词、不调用生成工具。

## 工具位置与调用方式

所有数据操作都通过本技能自带的命令行脚本完成，不要手改 `project.json`：

```bash
python "<本 SKILL.md 所在目录>/scripts/shotctl.py" <命令> [参数]
```

- 帮助：`python <shotctl> <命令> --help`；`<shotctl>` 指上面脚本的完整路径。
- 如 `python` 不存在，改用 `python3`。
- 缺省操作「当前项目」；有多个项目时加 `--project <slug 或片名>`（可放在参数任意位置）。
- 数据保存在 `~/.shotctl/`（`projects/<slug>/project.json` 和 `registry.json`），与对话无关，可跨会话继续。

## 工作流 A：立项 + 拆镜（用户给了剧本 / 大纲 / 一场戏）

1. **定项目**：还没建项目就先 `init`。片名用户没给就从内容里拟一个并说明。
   ```bash
   python <shotctl> init "片名" --desc "一句话梗概" --style "影像基调，如：低饱和、胶片颗粒、自然光"
   ```
   默认预设 `cinema`：2.39:1 宽银幕 / 24 fps / 院线真人电影。用户明确要别的画幅再加 `--preset flat`（1.85:1）、`16:9`、`9:16`，或 `--aspect 2:1` 直接指定。
   要把项目放进用户指定文件夹，加 `--dir <父目录>`。
2. **拆镜**：先完整读 `references/breakdown-guide.md`，按里面的时长标准、切镜方法和词表把这场戏拆成镜头，过一遍自检清单。
3. **写临时 JSON**：把这一场的镜头写成 JSON，放到工作区 `.shotctl-tmp/sceneN.json`（UTF-8，格式见拆镜规范）。
4. **导入**：
   ```bash
   python <shotctl> shots import --file "<工作区>/.shotctl-tmp/scene1.json" --scene 1
   ```
   重拆同一场加 `--replace-scene`（覆盖该场已有镜头）；只补几镜就直接追加（不加）。导入失败不会写入任何数据，按报错修 JSON 再导。
5. **自检 + 汇报**：
   ```bash
   python <shotctl> check
   python <shotctl> info
   ```
   汇报必须包含：场次、镜数、总时长、镜号范围、角色表、你替用户做的假设（补的景别/时长/转场）、`check` 的提醒。要看某场用 `shots list --scene N --brief`，要完整字段用 `shots list --json`。
6. 用户要表格文件时：`python <shotctl> export board --out "<工作区>/<片名>-分镜表.md"`。

多场戏：每场一个 JSON，依次 `--scene 1`、`--scene 2`……导入；别把整部片的几百个镜头塞进一次 import。

## 工作流 B：改镜 / 增删

- 改单个镜头（只传要改的字段）：
  ```bash
  python <shotctl> shot set S01-03 --dur 4.5 --camera 缓推 --action "新的画面描述" --dialogue "沈默：台词" --dialogue "阿棠：台词"
  ```
  清空对白或角色：`--dialogue ""`、`--chars ""`。字段与词表见 `references/breakdown-guide.md`。
- 加一镜（新镜号自动接在该场末尾）：
  ```bash
  python <shotctl> shot add --scene 2 --size 近景 --camera 固定 --dur 3 --action "……" --chars "沈默,阿棠" --loc 老屋 --dialogue "沈默：……" --sfx "雨声" --note "……"
  ```
- 删镜头：**必须先向用户确认**，确认后才运行 `python <shotctl> shot del S01-03 --yes`。没有 `--yes` 会被脚本拒绝，不要绕过。

## 工作流 C：镜头台账推进

状态只有五个：`待生成`（默认）→ `待审` → `已通过`；退回用 `需重抽`；放弃用 `暂弃`（导出剪辑表默认跳过暂弃镜头）。

```bash
python <shotctl> status S02-01 已通过 --asset "finals/S02-01_take3.mp4"
python <shotctl> status S02-04 待审 --asset "drafts/S02-04_v1.mp4"
python <shotctl> status S02-03 暂弃
```

- 「第 2 场全部通过」这类批量话术：先 `shots list --scene 2 --brief` 拿镜号，再逐镜 `status`，不要臆造镜号。
- `--asset` 记成片 / 待审素材文件名（相对路径即可），会进剪辑表的「采用素材」列；状态为已通过却缺素材时脚本会提醒。
- 用户问“拍到哪了 / 还差哪些”：`info` + `shots list --pending --brief`。

## 工作流 D：导出

```bash
python <shotctl> export timeline --out "<工作区>/<片名>-剪辑表.md"
python <shotctl> export timeline --out "<工作区>/<片名>-粗剪表.csv" --only-approved
python <shotctl> export board --out "<工作区>/<片名>-分镜表.md"
```

- `timeline` 是剪辑时间线表：镜号、时长、入点/出点时间码（按项目 fps 从 00:00:00:00 累加）、对白、状态、采用素材。`board` 是完整分镜表。
- `.md` 给人看；`.csv` 带 BOM，Excel 打开不乱码。
- 默认不含「暂弃」镜头，`--include-discarded` 可包含；`--only-approved` 只导出已通过镜头（粗剪定稿用）。
- 导出后把文件路径告诉用户并提醒可在预览里打开。

## 铁律

- 镜头事实以 `project.json` 为准：先查再答，不凭记忆报镜号、时长、状态。
- 不替用户编造已生成或已通过的镜头。用户只说“第 12 镜废了”没说怎么处理时，按用户原话记（多数是 `需重抽`），不确定就问一句。
- 重拆整场会覆盖已有镜头：执行 `--replace-scene` 前先用 `shots list --scene N --brief` 看清影响几镜，再动手。
- 不手改 `project.json`、`registry.json`；脚本报错时把错误原文转述给用户，不要静默重试。
- 本插件不联网、无连接器、无需授权，也不要声称自己能直接生成视频。
