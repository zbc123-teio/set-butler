---
name: set-butler
description: 片场管家：把剧本/大纲拆成标准分镜表并把镜头当台账管理时使用。典型说法：“把这场戏拆成镜头”“帮我拆镜 / 做分镜表”“新建一个电影项目”“登记一下第 12 镜的状态”“S02-03 已通过，素材是 xxx”“导出剪辑表 / 时间线表 / 分镜表”“第 1 场重拆一下”“现在拍到哪了 / 还有哪些镜头没通过”“沈默的镜头有哪些”“镜号重排一下”“撤销上一步 / 搞错了回退”“把删掉的镜头恢复回来 / 归档里有哪些镜头”“把项目导出备份 / 导入项目”。纯本地运行，不联网、不需要授权。
---

# 片场管家（set-butler）

把一部 AI 电影当成一个能跨天推进的项目来管：**拆镜 → 镜头台账 → 导出剪辑表**。不写提示词、不调用生成工具。删镜和整场重拆都不会真丢镜头：原件归档到项目旁的 `removed-shots.json`，另有写前快照可 `undo`。

## 工具位置与调用方式

所有数据操作都通过本技能自带的命令行脚本完成，不要手改 `project.json`：

```bash
python "<本 SKILL.md 所在目录>/scripts/shotctl.py" <命令> [参数]
```

- 帮助：`python <shotctl> <命令> --help`；`<shotctl>` 指上面脚本的完整路径。
- 如 `python` 不存在，改用 `python3`。
- 缺省操作「当前项目」；有多个项目时加 `--project <slug 或片名>`（可放在参数任意位置）。
- 数据保存在 `~/.shotctl/`（`projects/<slug>/project.json` 和 `registry.json`），与对话无关，可跨会话继续。
- 被移出镜头表的镜头原件归档在项目旁同目录的 `removed-shots.json`，与 `project.json` 平级，由脚本维护，不要手改。
- 每个项目的写操作快照在 `projects/<slug>/.history/`（最近 10 份），由脚本自动维护，不要手动改。

## 工作流 A：立项 + 拆镜（用户给了剧本 / 大纲 / 一场戏）

1. **定项目**：还没建项目就先 `init`。片名用户没给就从内容里拟一个并说明。
   ```bash
   python <shotctl> init "片名" --desc "一句话梗概" --style "影像基调，如：低饱和、胶片颗粒、自然光"
   ```
   默认预设 `cinema`：2.39:1 宽银幕 / 24 fps / 院线真人电影。用户明确要别的画幅再加 `--preset flat`（1.85:1）、`16:9`、`9:16`，或 `--aspect 2:1` 直接指定。
   要把项目放进用户指定文件夹，加 `--dir <父目录>`。
2. **拆镜**：先完整读 `references/breakdown-guide.md`，按里面的时长标准、切镜方法和词表把这场戏拆成镜头，过一遍自检清单。
3. **写临时 JSON**：把这一场的镜头写成 JSON，放到工作区 `.shotctl-tmp/sceneN.json`（UTF-8，格式见拆镜规范）。JSON 里只写画面内容，**不要写 `status` / `asset`**——写了导入也会忽略并在输出里提示（状态与素材是出片后的事）。
4. **导入**：
   ```bash
   python <shotctl> shots import --file "<工作区>/.shotctl-tmp/scene1.json" --scene 1
   ```
   重拆同一场加 `--replace-scene`：被换下的旧镜头不会消失，会先原样归档到 `removed-shots.json`（可用 `shots restore <旧镜号>` 找回，或 `undo` 整步撤回）。只补几镜就直接追加（不加）。导入失败不会写入任何数据，按报错修 JSON 再导。导入一律记成「待生成」，不能靠 JSON 把镜头标成已通过。
5. **自检 + 汇报**：
   ```bash
   python <shotctl> check
   python <shotctl> info
   ```
   汇报必须包含：场次、镜数、总时长、镜号范围、角色表、你替用户做的假设（补的景别/时长/转场）、`check` 的提醒。`check` 除单镜问题（超长、缺画面、已通过/待审却没素材）外，还会报跨镜不一致：角色名或场景名疑似有两种写法、对白说话人不在本镜 `chars` 里。这些只是提醒，**别擅自批量改名**——把哪几处不一致列给用户，问他要统一成哪个写法。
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
- 删镜头（从镜头表移出，不是真删）：**必须先向用户确认**，确认后才运行 `python <shotctl> shot del S01-03 --yes`。没有 `--yes` 会被脚本拒绝，不要绕过。脚本会把该镜原件（含状态、素材名）原样归档到项目旁的 `removed-shots.json`，并提示 `shots removed` / `shots restore S01-03` / `undo`；照实转告用户。删完若要让该场镜号连续，再用 `shots renumber`。
- 从归档找回镜头：`python <shotctl> shots restore S01-03`——恢复到镜头表并保持原状态与素材；原镜号已被占用时脚本会自动改挂到该场末尾并说明新镜号，照实转告。
- 重排镜号（删镜补回连续编号，不增删镜头）：
  ```bash
  python <shotctl> shots renumber --scene 2 --dry-run   # 先把映射给用户看
  python <shotctl> shots renumber --scene 2             # 用户确认后再执行
  ```
  重排只改 `id`，不改 `asset` 文件名；执行前提醒用户核对素材文件名里若带旧镜号要手动更新。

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
- 按角色或场景筛镜（集中给同一角色出片、查定妆一致性）：
  ```bash
  python <shotctl> shots list --char 沈默 --brief
  python <shotctl> shots list --loc 老屋堂屋 --brief
  ```
  可与 `--scene` / `--status` / `--pending` 叠加使用。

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

## 撤销、归档、重排与项目备份

```bash
python <shotctl> undo                                              # 撤销上一次写操作，可连续撤销（最多 10 步）
python <shotctl> shots removed                                    # 查看归档 removed-shots.json 里被移出的镜头
python <shotctl> shots restore S01-03                             # 把归档里的镜头恢复到镜头表
python <shotctl> shots renumber --scene 2 --dry-run                # 删镜后补连续镜号：先看映射
python <shotctl> project export --out "<工作区>/<片名>-项目.json"   # 整个项目导出成一个文件（备份 / 给搭档）
python <shotctl> project import "<文件>.json" --name 新片名 --slug 新目录名   # 导入为新项目（--name/--slug 可省）
```

- 每次写操作（`shot add/set/del`、`shots import`、`shots renumber`、`status`、`shots restore`）前，脚本自动把旧版本（连同 `removed-shots.json`）存进项目目录 `.history/`，保留最近 10 份。用户说“撤销 / 回退 / 搞错了 / 刚才那步不要了”就用 `undo`，一次退一步；退完把当前镜数和还能退几步告诉用户。
- `shot del` 和 `shots import --replace-scene` **不会真删镜头**：被移出镜头表的原件（全部字段，含状态与素材名）归档到项目旁同目录的 `removed-shots.json`。用户说“删掉的还能找回来吗 / 归档里有什么 / 恢复 S01-03”就分别用 `shots removed`、`shots restore <镜号>`。
- `shots restore <镜号>` 恢复最近一条同镜号归档并保持原状态与素材；若原镜号已被占用，脚本会自动挂到该场末尾并告知新镜号，照实转告。归档条目取出后即从 `removed-shots.json` 消失，想整步退回用 `undo`。
- `undo` 只能退本工具写过的操作，不含手改文件；退完再 `shots list` 确认一下结果再回复。
- `shots renumber` 会改已有镜号：先跑 `--dry-run` 把 `旧 → 新` 映射给用户确认，再执行；提醒已登记的 `asset` 文件名不会自动改。
- `project export` 导出的是单个项目的完整 JSON（镜头、状态、素材名、meta，连同 `removed-shots.json` 归档；不含 `.history/` 快照）；`project import` 永远新建项目并设为当前项目，slug 撞名会报错，不会覆盖已有项目。

## 铁律

- 镜头事实以 `project.json` 为准：先查再答，不凭记忆报镜号、时长、状态。
- 不替用户编造已生成或已通过的镜头。用户只说“第 12 镜废了”没说怎么处理时，按用户原话记（多数是 `需重抽`），不确定就问一句。
- 重拆整场（`--replace-scene`）前先用 `shots list --scene N --brief` 看清影响几镜，再动手；旧镜头会归档到 `removed-shots.json`，告诉用户可 `shots restore` 找回或 `undo` 撤回，不夸大也不隐瞒。
- 不手改 `project.json`、`registry.json`、`removed-shots.json` 和 `.history/` 里的快照；脚本报错时把错误原文转述给用户，不要静默重试。
- 本插件不联网、无连接器、无需授权，也不要声称自己能直接生成视频。
