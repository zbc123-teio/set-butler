#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""shotctl — 片场管家命令行工具。

管理 AI 电影项目：立项、拆镜导入、镜头台账（状态 / 成片素材）、检查、导出剪辑时间线表与分镜表、
写前快照与撤销、镜号重排、删镜 / 重拆归档与恢复（removed-shots.json）、项目导出 / 导入。
只依赖 Python 3.8+ 标准库，数据保存在本地 ~/.shotctl（可用环境变量 SHOTCTL_HOME 覆盖）。
"""

import argparse
import csv
import io
import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path

SCHEMA = "set-butler.project.v1"
EXPORT_SCHEMA = "set-butler.export.v1"
REMOVED_SCHEMA = "set-butler.removed.v1"
REMOVED_FILENAME = "removed-shots.json"
HISTORY_LIMIT = 10
STATUSES = ("待生成", "待审", "已通过", "需重抽", "暂弃")
SPEAKER_EXEMPT = ("画外", "旁白", "OS", "VO")
PENDING_STATUSES = ("待生成", "待审", "需重抽")
DEFAULT_STATUS = "待生成"
DEFAULT_TRANSITION = "硬切"
DEFAULT_CAMERA = "固定"
DEFAULT_DURATION = 3.0
PRESETS = {
    "cinema": ("2.39:1", 24, "院线真人电影"),
    "flat": ("1.85:1", 24, "院线真人电影"),
    "16:9": ("16:9", 24, "真人电影"),
    "9:16": ("9:16", 24, "竖屏短剧"),
}

FIELD_ALIASES = {
    "size": ("size", "shot_size", "景别"),
    "camera": ("camera", "movement", "运镜"),
    "duration": ("duration", "dur", "时长"),
    "action": ("action", "content", "画面", "画面内容"),
    "dialogue": ("dialogue", "lines", "对白"),
    "sfx": ("sfx", "sound", "音效", "声音"),
    "chars": ("chars", "characters", "角色"),
    "loc": ("loc", "location", "场景"),
    "transition": ("transition", "转场"),
    "note": ("note", "remark", "备注"),
    "status": ("status", "状态"),
    "asset": ("asset", "file", "成片", "素材"),
}


# ---------------------------------------------------------------- 基础工具

def reconfigure_stdio():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def now_iso():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def die(message, code=1):
    print(f"❌ {message}", file=sys.stderr)
    sys.exit(code)


def data_home():
    base = os.environ.get("SHOTCTL_HOME")
    return Path(base).expanduser() if base else Path.home() / ".shotctl"


def registry_path():
    return data_home() / "registry.json"


def load_registry():
    path = registry_path()
    if not path.is_file():
        return {"active": None, "projects": {}}
    try:
        reg = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(reg, dict):
            raise ValueError("顶层不是对象")
    except Exception as exc:
        die(f"注册表损坏，无法读取：{path}（{exc}）")
    reg.setdefault("active", None)
    reg.setdefault("projects", {})
    if not isinstance(reg["projects"], dict):
        die(f"注册表格式异常：{path}")
    return reg


def save_registry(reg):
    write_json_atomic(registry_path(), reg)


def write_json_atomic(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def load_project(path):
    path = Path(path)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        die(f"项目文件无法读取：{path}（{exc}）")
    if not isinstance(data, dict) or data.get("schema") != SCHEMA:
        die(f"不是片场管家的项目文件：{path}")
    data.setdefault("shots", [])
    data.setdefault("meta", {})
    data["_path"] = str(path.resolve())
    return data


def history_dir(proj):
    return Path(proj["_path"]).parent / ".history"


def removed_path(proj):
    return Path(proj["_path"]).parent / REMOVED_FILENAME


def load_removed(proj):
    """读取项目旁的 removed-shots.json：被移出镜头表的镜头原件归档。"""
    path = removed_path(proj)
    if not path.is_file():
        return {"schema": REMOVED_SCHEMA, "updated": "", "entries": []}
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(doc, dict) or not isinstance(doc.get("entries"), list):
            raise ValueError("格式异常")
    except Exception as exc:
        die(f"归档文件损坏，无法读取：{path}（{exc}）")
    doc.setdefault("schema", REMOVED_SCHEMA)
    doc.setdefault("updated", "")
    return doc


def save_removed(proj, doc):
    write_json_atomic(removed_path(proj), doc)


def archive_shots(proj, shots, operation):
    """把要移出镜头表的镜头原样存进项目旁的 removed-shots.json，不做真删除。"""
    if not shots:
        return 0
    doc = load_removed(proj)
    stamp = now_iso()
    for shot in shots:
        doc["entries"].append({
            "removed_at": stamp,
            "operation": operation,
            "scene": int(shot.get("scene", 1)),
            "shot": {k: v for k, v in shot.items() if not k.startswith("_")},
        })
    doc["schema"] = REMOVED_SCHEMA
    doc["updated"] = stamp
    save_removed(proj, doc)
    return len(shots)


def snapshot_project(proj, label=""):
    """写操作前把磁盘上的旧版本存进 .history/，连同 removed-shots.json 一起存，只保留最近 HISTORY_LIMIT 份。"""
    path = Path(proj["_path"])
    if not path.is_file():
        return
    try:
        previous = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return
    removed = None
    removed_file = removed_path(proj)
    if removed_file.is_file():
        try:
            removed = json.loads(removed_file.read_text(encoding="utf-8"))
        except Exception:
            removed = None
    hist = history_dir(proj)
    hist.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    write_json_atomic(hist / f"{stamp}.json", {"at": now_iso(), "label": label, "project": previous, "removed": removed})
    files = sorted(hist.glob("*.json"))
    for old in files[:-HISTORY_LIMIT]:
        try:
            old.unlink()
        except OSError:
            pass


def save_project(proj, label="", snapshot=True):
    if snapshot:
        snapshot_project(proj, label)
    path = Path(proj["_path"])
    clean = {k: v for k, v in proj.items() if not k.startswith("_")}
    clean["updated"] = now_iso()
    write_json_atomic(path, clean)
    proj["updated"] = clean["updated"]


def resolve_project(arg=None):
    reg = load_registry()
    if arg:
        candidate = Path(arg).expanduser()
        if candidate.is_dir() and (candidate / "project.json").is_file():
            return load_project(candidate / "project.json")
        if candidate.is_file():
            return load_project(candidate)
        entry = reg["projects"].get(arg)
        if entry:
            return load_project(entry["path"])
        for entry in reg["projects"].values():
            if entry.get("name") == arg:
                return load_project(entry["path"])
        die(f"找不到项目「{arg}」。用 list 查看已建项目，或用 --project <slug|目录|project.json> 指定。")
    active = reg.get("active")
    if active and active in reg["projects"]:
        return load_project(reg["projects"][active]["path"])
    if len(reg["projects"]) == 1:
        entry = next(iter(reg["projects"].values()))
        return load_project(entry["path"])
    if not reg["projects"]:
        die("还没有项目。先运行：shotctl init <片名>")
    die("有多个项目，请用 --project <slug> 指定，或先运行：shotctl use <slug>")


def fmt_sec(seconds):
    seconds = round(float(seconds), 1)
    if seconds >= 60:
        minutes = int(seconds // 60)
        rest = seconds - minutes * 60
        return f"{minutes} 分 {rest:04.1f} 秒"
    return f"{seconds:.1f} 秒"


def duration_text(total):
    """项目合计时长：不足 1 分钟只给一种写法，超过 1 分钟补上总秒数。"""
    total = round(float(total), 2)
    if total >= 60:
        return f"{fmt_sec(total)}（{total:g} 秒）"
    return fmt_sec(total)


def project_stats(proj):
    shots = proj.get("shots", [])
    counts = {status: 0 for status in STATUSES}
    for shot in shots:
        status = shot.get("status", DEFAULT_STATUS)
        counts[status] = counts.get(status, 0) + 1
    return {
        "count": len(shots),
        "total": round(sum(float(s.get("duration", 0) or 0) for s in shots), 2),
        "status": counts,
        "scenes": sorted({int(s.get("scene", 1)) for s in shots}),
    }


def md_cell(value, limit=None):
    text = str(value if value is not None else "")
    text = text.replace("\r\n", " ").replace("\n", " ").replace("\r", " ").replace("|", "\\|").strip()
    if limit and len(text) > limit:
        text = text[: limit - 1].rstrip() + "…"
    return text


def md_table(headers, rows):
    lines = ["| " + " | ".join(headers) + " |", "|" + "|".join([" --- "] * len(headers)) + "|"]
    for row in rows:
        lines.append("| " + " | ".join(md_cell(c) for c in row) + " |")
    return "\n".join(lines)


# ---------------------------------------------------------------- 数据规范化

def to_scene(value, fallback=1):
    try:
        number = int(value)
        return number if number >= 1 else fallback
    except Exception:
        return fallback


def make_slug(name, explicit=None):
    raw = (explicit if explicit else name).strip()
    slug = re.sub(r'[\\/:*?"<>|\r\n\t]+', "", raw)
    slug = re.sub(r"\s+", "-", slug).strip(".-")
    return slug[:48]


def normalize_dialogue(value):
    if value is None:
        return []
    if isinstance(value, dict):
        items = [value]
    elif isinstance(value, (list, tuple)):
        items = list(value)
    else:
        items = [line.strip() for line in re.split(r"[\r\n]+", str(value)) if line.strip()]
    out = []
    for item in items:
        if isinstance(item, dict):
            speaker = str(item.get("speaker") or item.get("who") or "").strip()
            line = str(item.get("line") or item.get("text") or "").strip()
            if speaker or line:
                out.append({"speaker": speaker, "line": line})
        else:
            text = str(item).strip()
            if not text:
                continue
            match = re.match(r"^([^:：]{1,16})[:：]\s*(.*)$", text)
            if match:
                out.append({"speaker": match.group(1).strip(), "line": match.group(2).strip()})
            else:
                out.append({"speaker": "", "line": text})
    return out


def normalize_names(value):
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        raw = []
        for item in value:
            raw.extend(re.split(r"[,，、;；]+", str(item)))
    else:
        raw = re.split(r"[,，、;；]+", str(value))
    out = []
    for name in raw:
        name = name.strip()
        if name and name not in out:
            out.append(name)
    return out


def dialogue_text(shot):
    parts = []
    for item in shot.get("dialogue", []) or []:
        speaker = (item.get("speaker") or "").strip()
        line = (item.get("line") or "").strip()
        if speaker and line:
            parts.append(f"{speaker}：{line}")
        elif line or speaker:
            parts.append(line or speaker)
    return "；".join(parts)


def pick(raw, field, default=None):
    for key in FIELD_ALIASES[field]:
        if key in raw and raw[key] is not None:
            return raw[key]
    return default


def normalize_shot(raw, default_scene=1, errors=None, ignore_state=False):
    errs = errors if errors is not None else []
    if not isinstance(raw, dict):
        errs.append("每个镜头必须是 JSON 对象")
        return None

    scene_raw = raw.get("scene", raw.get("场次", default_scene))
    try:
        scene = int(scene_raw)
        if scene < 1:
            raise ValueError
    except Exception:
        errs.append(f"场次无效：{scene_raw!r}（应为正整数）")
        scene = to_scene(default_scene, 1)

    dur_raw = pick(raw, "duration", DEFAULT_DURATION)
    try:
        duration = round(float(dur_raw), 2)
        if duration <= 0:
            raise ValueError
    except Exception:
        errs.append(f"时长无效：{dur_raw!r}（应为大于 0 的秒数）")
        duration = DEFAULT_DURATION

    if ignore_state:
        status = DEFAULT_STATUS
        asset = ""
    else:
        status = str(pick(raw, "status", DEFAULT_STATUS) or DEFAULT_STATUS).strip()
        if status not in STATUSES:
            errs.append(f"未知状态「{status}」，可选：{'、'.join(STATUSES)}")
            status = DEFAULT_STATUS
        asset = str(pick(raw, "asset", "") or "").strip()

    return {
        "scene": scene,
        "size": str(pick(raw, "size", "") or "").strip(),
        "camera": str(pick(raw, "camera", "") or "").strip() or DEFAULT_CAMERA,
        "duration": duration,
        "action": str(pick(raw, "action", "") or "").strip(),
        "chars": normalize_names(pick(raw, "chars", [])),
        "loc": str(pick(raw, "loc", "") or "").strip(),
        "dialogue": normalize_dialogue(pick(raw, "dialogue", [])),
        "sfx": str(pick(raw, "sfx", "") or "").strip(),
        "transition": str(pick(raw, "transition", "") or "").strip() or DEFAULT_TRANSITION,
        "status": status,
        "asset": asset,
        "note": str(pick(raw, "note", "") or "").strip(),
    }


def shot_order_key(shot):
    match = re.search(r"-(\d+)$", str(shot.get("id", "")))
    return (int(match.group(1)) if match else 10 ** 6, str(shot.get("id", "")))


def max_shot_index(shots, scene):
    pattern = re.compile(rf"^S{int(scene):02d}-(\d+)$")
    highest = 0
    for shot in shots:
        match = pattern.match(str(shot.get("id", "")))
        if match:
            highest = max(highest, int(match.group(1)))
    return highest


def make_shot_id(scene, index):
    return f"S{int(scene):02d}-{int(index):02d}"


def sort_shots(shots):
    shots.sort(key=lambda s: (int(s.get("scene", 1)), shot_order_key(s)))


def find_shot(proj, shot_id):
    wanted = str(shot_id).strip().upper()
    for shot in proj["shots"]:
        if str(shot.get("id", "")).upper() == wanted:
            return shot
    ids = [s["id"] for s in proj["shots"][:12]]
    hint = "、".join(ids) + (" …" if len(proj["shots"]) > 12 else "")
    die(f"找不到镜头「{shot_id}」。现有镜头：{hint or '（空）'}；完整列表用 shots list")


def describe_shot(shot):
    parts = [
        shot["id"],
        f"场{shot['scene']}",
        shot.get("size") or "未定景别",
        shot.get("camera") or DEFAULT_CAMERA,
        f"{float(shot.get('duration', 0)):g} 秒",
        shot.get("status", DEFAULT_STATUS),
    ]
    if shot.get("asset"):
        parts.append(f"素材：{shot['asset']}")
    return " · ".join(parts)


# ---------------------------------------------------------------- 命令

def cmd_init(args):
    name = args.name.strip()
    if not name:
        die("片名不能为空")
    slug = make_slug(name, args.slug)
    if not slug:
        if args.slug:
            die("--slug 去掉非法字符后为空，请换一个目录名")
        slug = "film-" + datetime.now().strftime("%y%m%d-%H%M%S")
    reg = load_registry()
    if slug in reg["projects"]:
        die(f"已有同名项目「{slug}」。换一个 --slug，或直接对已有项目操作。")

    preset_aspect, preset_fps, preset_format = PRESETS[args.preset]
    aspect = (args.aspect or preset_aspect).strip()
    fps = args.fps if args.fps else preset_fps
    if args.fps is not None and args.fps <= 0:
        die("--fps 必须大于 0")

    if args.dir:
        project_dir = Path(args.dir).expanduser().resolve() / slug
    else:
        project_dir = data_home() / "projects" / slug
    project_path = project_dir / "project.json"
    if project_path.exists():
        die(f"项目目录已存在：{project_dir}。换一个 --slug，或直接对已有项目操作。")

    stamp = now_iso()
    proj = {
        "schema": SCHEMA,
        "name": name,
        "slug": slug,
        "created": stamp,
        "updated": stamp,
        "meta": {
            "format": args.format or preset_format,
            "aspect": aspect,
            "fps": fps,
            "logline": (args.desc or "").strip(),
            "style": (args.style or "").strip(),
        },
        "shots": [],
    }
    write_json_atomic(project_path, proj)
    reg["projects"][slug] = {
        "name": name,
        "slug": slug,
        "path": str(project_path.resolve()),
        "created": stamp,
        "updated": stamp,
    }
    reg["active"] = slug
    save_registry(reg)

    print(f"✅ 已建项目《{name}》（slug：{slug}）并设为当前项目")
    print(f"   项目文件：{project_path.resolve()}")
    print(f"   画幅：{aspect} · {fps} fps · {proj['meta']['format']}")
    print("   下一步：把拆好的镜头写成 JSON，再运行 shots import --file <文件> --scene 1")


def cmd_list(args):
    reg = load_registry()
    if not reg["projects"]:
        print("还没有项目。用 init <片名> 新建一个。")
        return
    print("当前项目带 * 号：")
    for slug, entry in sorted(reg["projects"].items(), key=lambda kv: kv[1].get("updated", ""), reverse=True):
        path = Path(entry.get("path", ""))
        marker = "*" if reg.get("active") == slug else " "
        try:
            proj = json.loads(path.read_text(encoding="utf-8"))
            stats = project_stats(proj)
            meta = proj.get("meta", {})
            updated = str(proj.get("updated", ""))[:10]
            passed = stats["status"].get("已通过", 0)
            print(
                f"{marker} {slug} 《{proj.get('name', entry.get('name', slug))}》 "
                f"{meta.get('aspect', '?')} · {stats['count']} 镜 · {fmt_sec(stats['total'])} · 已通过 {passed}/{stats['count']} · 更新 {updated}"
            )
        except Exception:
            print(f"{marker} {slug} 《{entry.get('name', slug)}》（文件缺失或损坏：{path}）")


def cmd_use(args):
    reg = load_registry()
    slug = args.slug.strip()
    if slug not in reg["projects"]:
        for key, entry in reg["projects"].items():
            if entry.get("name") == slug:
                slug = key
                break
        else:
            die(f"没有项目「{args.slug}」。用 list 查看已建项目。")
    reg["active"] = slug
    save_registry(reg)
    print(f"✅ 当前项目已切换为《{reg['projects'][slug].get('name', slug)}》（{slug}）")


def cmd_info(args):
    proj = resolve_project(args.project)
    if args.json:
        clean = {k: v for k, v in proj.items() if not k.startswith("_")}
        print(json.dumps(clean, ensure_ascii=False, indent=2))
        return
    meta = proj.get("meta", {})
    stats = project_stats(proj)
    print(f"项目：《{proj.get('name', '')}》（slug：{proj.get('slug', '')}）")
    print(f"文件：{proj['_path']}")
    print(f"规格：{meta.get('format', '未定')} · {meta.get('aspect', '未定')} · {meta.get('fps', '?')} fps")
    if meta.get("logline"):
        print(f"一句话：{meta['logline']}")
    if meta.get("style"):
        print(f"影像基调：{meta['style']}")
    print(f"镜头：{stats['count']} 个 · 总时长 {duration_text(stats['total'])}")
    counts = " · ".join(f"{status} {stats['status'].get(status, 0)}" for status in STATUSES)
    print(f"状态：{counts}")
    if stats["scenes"]:
        per_scene = []
        for scene in stats["scenes"]:
            scene_shots = [s for s in proj["shots"] if int(s.get("scene", 1)) == scene]
            scene_total = sum(float(s.get("duration", 0) or 0) for s in scene_shots)
            per_scene.append(f"第 {scene} 场 {len(scene_shots)} 镜 {fmt_sec(scene_total)}")
        print("场次：" + "；".join(per_scene))
    role_counts = {}
    for shot in proj["shots"]:
        for name in shot.get("chars", []) or []:
            role_counts[name] = role_counts.get(name, 0) + 1
    if role_counts:
        ranked = sorted(role_counts.items(), key=lambda kv: (-kv[1], kv[0]))
        print("角色：" + "、".join(f"{name}({count} 镜)" for name, count in ranked))
    removed_doc = load_removed(proj)
    removed_count = len(removed_doc.get("entries", []))
    if removed_count:
        print(f"归档：{removed_count} 镜已移出镜头表（{REMOVED_FILENAME}；shots removed 查看，shots restore <镜号> 恢复）")


def cmd_shot_add(args):
    proj = resolve_project(args.project)
    action = (args.action or "").strip()
    if not action:
        die("缺少 --action（这一镜的画面内容）")
    default_scene = to_scene(args.scene, 1)
    raw = {
        "scene": default_scene,
        "size": args.size or "",
        "camera": args.camera or "",
        "duration": args.dur if args.dur is not None else DEFAULT_DURATION,
        "action": action,
        "chars": args.chars or "",
        "loc": args.loc or "",
        "dialogue": args.dialogue or [],
        "sfx": args.sfx or "",
        "transition": args.transition or "",
        "note": args.note or "",
        "status": args.status or DEFAULT_STATUS,
        "asset": args.asset or "",
    }
    errors = []
    shot = normalize_shot(raw, default_scene=default_scene, errors=errors)
    if errors:
        die("无法添加镜头：\n  - " + "\n  - ".join(errors))
    index = max_shot_index(proj["shots"], shot["scene"]) + 1
    shot = {"id": make_shot_id(shot["scene"], index), **shot}
    proj["shots"].append(shot)
    sort_shots(proj["shots"])
    save_project(proj, f"shot add {shot['id']}")
    print(f"✅ 已添加 {describe_shot(shot)}")
    print(f"   画面：{shot['action']}")
    if shot["dialogue"]:
        print(f"   对白：{dialogue_text(shot)}")


def cmd_shots_import(args):
    proj = resolve_project(args.project)
    if args.file == "-":
        text = sys.stdin.read()
    else:
        path = Path(args.file).expanduser()
        if not path.is_file():
            die(f"找不到导入文件：{path}")
        text = path.read_text(encoding="utf-8-sig")
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        die(f"JSON 解析失败：{exc}")
    except Exception as exc:
        die(f"无法读取导入文件：{exc}")

    explicit_scene = args.scene is not None
    if isinstance(data, dict):
        if "shots" not in data or not isinstance(data["shots"], list):
            die('JSON 需为镜头数组，或 {"scene": 场次, "shots": [...]} 对象')
        items = data["shots"]
        if not explicit_scene and "scene" in data:
            try:
                default_scene = int(data["scene"])
                if default_scene < 1:
                    raise ValueError
            except Exception:
                die(f"JSON 里的 scene 无效：{data['scene']!r}")
        else:
            default_scene = to_scene(args.scene, 1)
    elif isinstance(data, list):
        items = data
        default_scene = to_scene(args.scene, 1)
    else:
        die('JSON 需为镜头数组，或 {"scene": 场次, "shots": [...]} 对象')

    if not items:
        die("没有可导入的镜头（列表为空）")

    errors = []
    shots = []
    ignored_state = 0
    for idx, raw in enumerate(items, 1):
        errs = []
        if isinstance(raw, dict):
            if pick(raw, "status", None) not in (None, "") or pick(raw, "asset", None) not in (None, ""):
                ignored_state += 1
        shot = normalize_shot(raw, default_scene=default_scene, errors=errs, ignore_state=True)
        if shot is not None and not shot["action"]:
            errs.append("缺少画面内容（action）")
        for err in errs:
            errors.append(f"第 {idx} 个镜头：{err}")
        if shot is not None:
            shots.append(shot)
    if errors:
        die("导入中止，未写入任何数据：\n  - " + "\n  - ".join(errors))

    scenes_touched = sorted({s["scene"] for s in shots})
    scene_text = "、".join(str(s) for s in scenes_touched)
    label = f"shots import 第 {scene_text} 场" + ("（重拆）" if args.replace_scene else "")
    removed = 0
    if args.replace_scene:
        replaced = [s for s in proj["shots"] if int(s.get("scene", 1)) in scenes_touched]
        removed = len(replaced)
        # 先存快照，再把被换下的旧镜头原样归档到项目旁的 removed-shots.json
        snapshot_project(proj, label)
        archive_shots(proj, replaced, f"{label}：整场重拆移出")
        proj["shots"] = [s for s in proj["shots"] if int(s.get("scene", 1)) not in scenes_touched]

    counters = {scene: max_shot_index(proj["shots"], scene) for scene in scenes_touched}
    added = []
    for shot in shots:
        scene = shot["scene"]
        counters[scene] += 1
        shot_id = make_shot_id(scene, counters[scene])
        record = {"id": shot_id, **shot}
        proj["shots"].append(record)
        added.append(record)
    sort_shots(proj["shots"])
    save_project(proj, label, snapshot=not args.replace_scene)

    per_scene = []
    for scene in scenes_touched:
        scene_added = [s for s in added if s["scene"] == scene]
        total = sum(float(s["duration"]) for s in scene_added)
        per_scene.append(
            f"第 {scene} 场：{len(scene_added)} 镜 / {fmt_sec(total)}（{scene_added[0]['id']} – {scene_added[-1]['id']}）"
        )
    print("✅ 已导入 " + "；".join(per_scene))
    if args.replace_scene:
        if removed:
            print(f"   已移出原有 {removed} 镜：原件归档在项目旁的 {REMOVED_FILENAME}（shots removed 查看 / shots restore <镜号> 恢复 / undo 撤回）")
        else:
            print("   原有 0 镜被替换")
    if ignored_state:
        print(
            f"   注意：{ignored_state} 镜的 JSON 里带了 status/asset，已忽略——拆镜只登记内容，"
            "状态和素材请用 status / shot set 登记"
        )
    stats = project_stats(proj)
    print(f"   项目合计：{stats['count']} 镜 / {duration_text(stats['total'])}")


def cmd_shot_set(args):
    proj = resolve_project(args.project)
    shot = find_shot(proj, args.id)
    changed = []

    def text_field(name, value, label, allow_empty=True):
        value = value.strip()
        if not allow_empty and not value:
            die(f"{label} 不能设为空")
        shot[name] = value
        changed.append(f"{label}={value if len(value) <= 24 else value[:23] + '…'}")

    if args.size is not None:
        text_field("size", args.size, "景别")
    if args.camera is not None:
        text_field("camera", args.camera, "运镜")
    if args.dur is not None:
        if args.dur <= 0:
            die("--dur 必须大于 0")
        shot["duration"] = round(float(args.dur), 2)
        changed.append(f"时长={shot['duration']:g}")
    if args.action is not None:
        text_field("action", args.action, "画面", allow_empty=False)
    if args.chars is not None:
        shot["chars"] = normalize_names(args.chars)
        changed.append("角色=" + ("、".join(shot["chars"]) if shot["chars"] else "（空）"))
    if args.loc is not None:
        text_field("loc", args.loc, "场景")
    if args.dialogue is not None:
        if len(args.dialogue) == 1 and not args.dialogue[0].strip():
            shot["dialogue"] = []
        else:
            shot["dialogue"] = normalize_dialogue(args.dialogue)
        changed.append("对白=" + (dialogue_text(shot) if shot["dialogue"] else "（空）"))
    if args.sfx is not None:
        text_field("sfx", args.sfx, "音效")
    if args.transition is not None:
        text_field("transition", args.transition, "转场")
    if args.note is not None:
        text_field("note", args.note, "备注")
    if args.asset is not None:
        text_field("asset", args.asset, "素材")
    if args.status is not None:
        shot["status"] = args.status
        changed.append(f"状态={args.status}")

    if not changed:
        print("没有传入要修改的字段。可用 --help 查看 shot set 支持的字段。")
        return
    save_project(proj, f"shot set {shot['id']}")
    print(f"✅ 已更新 {shot['id']}：" + "；".join(changed))
    if shot["status"] == "已通过" and not shot.get("asset"):
        print("   提示：已通过但未登记成片素材，可加 --asset <文件名> 方便剪辑表对账。")


def cmd_shot_del(args):
    if not args.yes:
        die("把镜头移出镜头表需先向用户确认，确认后加 --yes 再执行（原件会归档到 removed-shots.json，不会丢）。")
    proj = resolve_project(args.project)
    shot = find_shot(proj, args.id)
    snapshot_project(proj, f"shot del {shot['id']}")
    archive_shots(proj, [shot], f"shot del {shot['id']}（移出镜头表）")
    proj["shots"] = [s for s in proj["shots"] if s is not shot]
    save_project(proj, snapshot=False)
    print(f"✅ 已把 {shot['id']} 移出镜头表（{shot.get('action', '')[:24]}）")
    print(f"   原件已归档到项目旁的 {REMOVED_FILENAME}：shots removed 查看 / shots restore {shot['id']} 恢复 / undo 撤回")
    print("   若要让该场镜号连续，再运行 shots renumber --scene " + str(int(shot.get("scene", 1))))


def cmd_shots_list(args):
    proj = resolve_project(args.project)
    shots = list(proj["shots"])
    if args.scene is not None:
        shots = [s for s in shots if int(s.get("scene", 1)) == args.scene]
    if args.status:
        wanted = set(args.status)
        shots = [s for s in shots if s.get("status") in wanted]
    if args.pending:
        shots = [s for s in shots if s.get("status") in PENDING_STATUSES]
    if args.char:
        wanted_char = args.char.strip()
        shots = [s for s in shots if wanted_char in [str(n).strip() for n in (s.get("chars") or [])]]
    if args.loc:
        wanted_loc = args.loc.strip()
        shots = [s for s in shots if str(s.get("loc", "")).strip() == wanted_loc]
    if not shots:
        print("没有符合条件的镜头。")
        return
    if args.json:
        print(json.dumps(shots, ensure_ascii=False, indent=2))
        return
    if args.brief:
        headers = ["镜号", "场", "景别", "运镜", "时长", "状态", "画面"]
        rows = [
            [s["id"], s["scene"], s.get("size", ""), s.get("camera", ""), f"{float(s['duration']):g}s", s.get("status", ""), s.get("action", "")]
            for s in shots
        ]
        action_limit = 22
    else:
        headers = ["镜号", "场", "景别", "运镜", "时长", "画面", "对白", "状态", "素材"]
        rows = [
            [
                s["id"],
                s["scene"],
                s.get("size", ""),
                s.get("camera", ""),
                f"{float(s['duration']):g}s",
                s.get("action", ""),
                dialogue_text(s),
                s.get("status", ""),
                s.get("asset", ""),
            ]
            for s in shots
        ]
        action_limit = 32
    # 表格里长文本截断，完整内容用 --json
    display_rows = []
    for s, row in zip(shots, rows):
        if args.brief:
            row[6] = md_cell(row[6], action_limit)
        else:
            row[5] = md_cell(row[5], action_limit)
            row[6] = md_cell(row[6], 20)
            row[8] = md_cell(row[8], 24)
        for cell_idx in (2, 3):
            row[cell_idx] = md_cell(row[cell_idx], 8)
        display_rows.append(row)
    print(md_table(headers, display_rows))
    total = sum(float(s["duration"]) for s in shots)
    print(f"\n共 {len(shots)} 镜 · 总时长 {duration_text(total)}")


def cmd_status(args):
    if args.to is None and args.asset is None:
        die("用法：status <镜号> <新状态> [--asset 成片文件]，或 status <镜号> --asset 成片文件")
    proj = resolve_project(args.project)
    shot = find_shot(proj, args.id)
    old = shot.get("status", DEFAULT_STATUS)
    if args.to is not None:
        shot["status"] = args.to
    if args.asset is not None:
        shot["asset"] = args.asset.strip()
    save_project(proj, f"status {shot['id']} → {shot['status']}")
    if args.to is not None and args.to != old:
        print(f"✅ {shot['id']}：{old} → {shot['status']}")
    else:
        print(f"✅ {shot['id']} 已更新")
    print("   " + describe_shot(shot))
    if shot["status"] == "已通过" and not shot.get("asset"):
        print("   提示：已通过但未登记成片素材，加 --asset <文件名> 方便剪辑表对账。")


def cmd_undo(args):
    proj = resolve_project(args.project)
    hist = history_dir(proj)
    files = sorted(hist.glob("*.json")) if hist.is_dir() else []
    if not files:
        die("没有可撤销的操作（这个项目还没有历史快照；undo 只能撤销建项目之后的写操作）。")
    target = files[-1]
    try:
        record = json.loads(target.read_text(encoding="utf-8"))
        restored = record["project"]
        if not isinstance(restored, dict) or restored.get("schema") != SCHEMA:
            raise ValueError("快照内容不是有效项目")
    except Exception as exc:
        die(f"最近一份快照损坏，无法撤销：{target}（{exc}）")
    restored["updated"] = now_iso()
    write_json_atomic(Path(proj["_path"]), restored)
    if "removed" in record:
        # 归档文件也跟随回滚，避免撤销后 removed-shots.json 里留下重复条目
        archive_path = removed_path(proj)
        if isinstance(record["removed"], dict):
            write_json_atomic(archive_path, record["removed"])
        elif archive_path.exists():
            try:
                archive_path.unlink()
            except OSError:
                pass
    try:
        target.unlink()
    except OSError:
        pass
    stats = project_stats(restored)
    at = str(record.get("at", "")).replace("T", " ")[:19]
    print(f"✅ 已撤销「{record.get('label') or '上一次操作'}」，项目回到 {at} 的状态")
    print(f"   现在：{stats['count']} 镜 · 总时长 {duration_text(stats['total'])}；还能继续撤销 {len(files) - 1} 步")


def cmd_shots_renumber(args):
    proj = resolve_project(args.project)
    if not proj["shots"]:
        die("项目里还没有镜头。")
    if args.scene is not None:
        scenes = [args.scene]
        if not any(int(s.get("scene", 1)) == args.scene for s in proj["shots"]):
            die(f"第 {args.scene} 场没有镜头。")
    else:
        scenes = sorted({int(s.get("scene", 1)) for s in proj["shots"]})
    changes = []
    for scene in scenes:
        scene_shots = [s for s in proj["shots"] if int(s.get("scene", 1)) == scene]
        scene_shots.sort(key=shot_order_key)
        for index, shot in enumerate(scene_shots, 1):
            new_id = make_shot_id(scene, index)
            old_id = str(shot.get("id", "?"))
            if old_id != new_id:
                changes.append((old_id, new_id))
                shot["id"] = new_id
    if not changes:
        print("镜号本来就是连续的，无需重排。")
        return
    print(("将" if args.dry_run else "已") + f"重排 {len(changes)} 个镜号：")
    for old_id, new_id in changes:
        print(f"  {old_id} → {new_id}")
    if args.dry_run:
        print("（--dry-run，未写入；去掉 --dry-run 才会生效）")
        return
    sort_shots(proj["shots"])
    save_project(proj, f"shots renumber 第 {'、'.join(str(s) for s in scenes)} 场")
    print("✅ 镜号已重排。已登记素材不会自动改名：若 asset 文件名里带旧镜号")
    print("   （如 finals/S01-04_take2.mp4），请核对后用 shot set <镜号> --asset <新文件名> 更新。")


def cmd_shots_removed(args):
    proj = resolve_project(args.project)
    doc = load_removed(proj)
    entries = list(doc.get("entries", []))
    if not entries:
        print(f"归档里是空的（删镜或整场重拆移出的镜头会原样存到项目旁的 {REMOVED_FILENAME}）。")
        return
    if args.json:
        print(json.dumps(doc, ensure_ascii=False, indent=2))
        return
    headers = ["镜号", "场", "景别", "运镜", "时长", "状态", "移出原因", "移出时间", "画面"]
    rows = []
    for entry in reversed(entries):
        shot = entry.get("shot") or {}
        rows.append([
            shot.get("id", ""),
            shot.get("scene", ""),
            shot.get("size", ""),
            shot.get("camera", ""),
            f"{float(shot.get('duration', 0) or 0):g}s",
            shot.get("status", ""),
            entry.get("operation", ""),
            str(entry.get("removed_at", "")).replace("T", " ")[:19],
            md_cell(shot.get("action", ""), 24),
        ])
    print(md_table(headers, rows))
    print(f"\n归档共 {len(entries)} 镜（{removed_path(proj)}）")
    print("用 shots restore <镜号> 恢复最近一条同镜号记录。")


def cmd_shots_restore(args):
    proj = resolve_project(args.project)
    doc = load_removed(proj)
    wanted = str(args.id).strip().upper()
    matches = [e for e in doc["entries"] if str((e.get("shot") or {}).get("id", "")).upper() == wanted]
    if not matches:
        die(f"归档里没有镜号「{args.id}」。用 shots removed 查看已归档镜头。")
    entry = matches[-1]
    raw_shot = entry.get("shot") if isinstance(entry.get("shot"), dict) else None
    if not raw_shot or not str(raw_shot.get("id", "")).strip():
        die("这条归档记录不完整（缺少镜头内容或镜号），无法恢复。")
    shot = normalize_shot(raw_shot, default_scene=to_scene(raw_shot.get("scene"), 1))
    shot["status"] = raw_shot.get("status") if raw_shot.get("status") in STATUSES else DEFAULT_STATUS
    shot["asset"] = str(raw_shot.get("asset", "") or "").strip()
    shot["scene"] = to_scene(raw_shot.get("scene"), 1)
    original_id = str(raw_shot.get("id", "")).strip()
    scene = shot["scene"]
    existing = {str(s.get("id", "")).upper() for s in proj["shots"]}
    new_id = original_id
    note = ""
    if original_id.upper() in existing:
        index = max_shot_index(proj["shots"], scene) + 1
        candidate = make_shot_id(scene, index)
        while candidate.upper() in existing:
            index += 1
            candidate = make_shot_id(scene, index)
        new_id = candidate
        note = f"（原镜号 {original_id} 已被占用，改挂为 {new_id}）"
    snapshot_project(proj, f"shots restore {new_id}")
    doc["entries"].remove(entry)
    doc["updated"] = now_iso()
    save_removed(proj, doc)
    record = {"id": new_id, **shot}
    proj["shots"].append(record)
    sort_shots(proj["shots"])
    save_project(proj, snapshot=False)
    print(f"✅ 已从归档恢复 {describe_shot(record)}{note}")
    if record["status"] == "已通过" and not record.get("asset"):
        print("   提示：状态是「已通过」但归档里没有素材名，可用 shot set " + new_id + " --asset <文件名> 补登。")


def cmd_project_export(args):
    proj = resolve_project(args.project)
    legacy = {k: v for k, v in proj.items() if not k.startswith("_")}
    removed_doc = load_removed(proj)
    payload = {
        "schema": EXPORT_SCHEMA,
        "exported_at": now_iso(),
        "project": legacy,
        "removed": removed_doc,
    }
    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    if not args.out:
        sys.stdout.write(text)
        return
    out = Path(args.out).expanduser().resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    stats = project_stats(legacy)
    archived = len(removed_doc.get("entries", []))
    print(f"✅ 已导出项目《{legacy.get('name', '')}》：{out}")
    tail = f"，另含 {archived} 镜归档（removed-shots.json）" if archived else ""
    print(f"   {stats['count']} 镜 · 总时长 {duration_text(stats['total'])}{tail}；对方用 project import \"{out}\" 导入")


def cmd_project_import(args):
    path = Path(args.file).expanduser()
    if not path.is_file():
        die(f"找不到项目文件：{path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception as exc:
        die(f"文件无法读取：{path}（{exc}）")
    src = data.get("project") if isinstance(data, dict) and isinstance(data.get("project"), dict) else data
    if not isinstance(src, dict) or src.get("schema") != SCHEMA:
        die("不是片场管家导出的项目文件（缺少 schema = set-butler.project.v1）。")
    removed_src = None
    if isinstance(data, dict) and data.get("schema") == EXPORT_SCHEMA:
        raw_removed = data.get("removed")
        if isinstance(raw_removed, dict) and isinstance(raw_removed.get("entries"), list):
            removed_src = [e for e in raw_removed["entries"] if isinstance(e, dict) and isinstance(e.get("shot"), dict)]
    raw_shots = src.get("shots", [])
    if not isinstance(raw_shots, list):
        die("项目文件里的 shots 不是列表。")
    name = (args.name or str(src.get("name", "") or "")).strip()
    if not name:
        die("项目文件里没有片名，请用 --name 指定。")
    slug = make_slug(name, args.slug)
    if not slug:
        die("--slug 去掉非法字符后为空，请换一个目录名。")
    reg = load_registry()
    if slug in reg["projects"]:
        die(f"已有同名项目「{slug}」；用 --slug <新目录名> 换一个，或在原项目上继续操作。")

    src_meta = src.get("meta") if isinstance(src.get("meta"), dict) else {}
    meta = dict(src_meta)
    meta.setdefault("format", "")
    meta.setdefault("aspect", "2.39:1")
    try:
        fps = int(meta.get("fps", 24) or 24)
        if fps <= 0:
            raise ValueError
    except Exception:
        fps = 24
    meta["fps"] = fps
    meta.setdefault("logline", "")
    meta.setdefault("style", "")

    errors = []
    shots = []
    used_ids = set()
    changed_ids = []
    counters = {}
    for idx, raw in enumerate(raw_shots, 1):
        if not isinstance(raw, dict):
            errors.append(f"第 {idx} 个镜头不是 JSON 对象")
            continue
        errs = []
        shot = normalize_shot(raw, default_scene=to_scene(raw.get("scene"), 1), errors=errs)
        if errs:
            for err in errs:
                errors.append(f"第 {idx} 个镜头：{err}")
            continue
        scene = shot["scene"]
        raw_id = str(raw.get("id", "") or "").strip()
        if re.match(r"^S\d{2,}-\d{2,}$", raw_id) and raw_id not in used_ids:
            shot_id = raw_id
            counters[scene] = max(counters.get(scene, 0), int(raw_id.rsplit("-", 1)[1]))
        else:
            counters[scene] = counters.get(scene, 0) + 1
            shot_id = make_shot_id(scene, counters[scene])
            while shot_id in used_ids:
                counters[scene] += 1
                shot_id = make_shot_id(scene, counters[scene])
            changed_ids.append(f"第 {idx} 个（{raw_id or '无镜号'} → {shot_id}）")
        used_ids.add(shot_id)
        shots.append({"id": shot_id, **shot})
    if errors:
        die("导入中止，未写入任何数据：\n  - " + "\n  - ".join(errors))
    sort_shots(shots)

    stamp = now_iso()
    if args.dir:
        project_dir = Path(args.dir).expanduser().resolve() / slug
    else:
        project_dir = data_home() / "projects" / slug
    project_path = project_dir / "project.json"
    if project_path.exists():
        die(f"项目目录已存在：{project_dir}；用 --slug 换一个。")
    proj = {
        "schema": SCHEMA,
        "name": name,
        "slug": slug,
        "created": str(src.get("created", "") or stamp),
        "updated": stamp,
        "meta": meta,
        "shots": shots,
    }
    write_json_atomic(project_path, proj)
    reg["projects"][slug] = {
        "name": name,
        "slug": slug,
        "path": str(project_path.resolve()),
        "created": proj["created"],
        "updated": stamp,
    }
    reg["active"] = slug
    save_registry(reg)
    if removed_src:
        write_json_atomic(
            project_dir / REMOVED_FILENAME,
            {"schema": REMOVED_SCHEMA, "updated": stamp, "entries": list(removed_src)},
        )
    stats = project_stats(proj)
    print(f"✅ 已导入项目《{name}》（slug：{slug}）并设为当前项目")
    print(f"   项目文件：{project_path.resolve()}")
    counts = " · ".join(f"{status} {stats['status'].get(status, 0)}" for status in STATUSES)
    print(f"   {stats['count']} 镜 · 总时长 {duration_text(stats['total'])}；{counts}")
    if removed_src:
        print(f"   同时带入 {len(removed_src)} 镜归档（{REMOVED_FILENAME}；shots removed 查看）")
    if changed_ids:
        shown = "、".join(changed_ids[:5]) + (" …" if len(changed_ids) > 5 else "")
        print(f"   有 {len(changed_ids)} 镜的镜号无效或重复，已重新编号：{shown}")


def normalize_token(name):
    text = str(name or "").strip()
    text = re.sub(r"[（(][^）)]*[）)]", "", text)
    text = re.sub(r"[\s·・,，。.、!！?？:：'\"“”‘’\-—_]+", "", text)
    return text


def suspected_variants(names):
    """在一组名称里找疑似同一对象的多种写法：归一化后相同或互为包含。"""
    pairs = []
    items = sorted(set(names), key=lambda n: (len(n), n))
    for i, name in enumerate(items):
        norm = normalize_token(name)
        if not norm:
            continue
        for other in items[i + 1:]:
            other_norm = normalize_token(other)
            if not other_norm:
                continue
            if norm == other_norm or norm in other_norm or other_norm in norm:
                pairs.append((name, other))
    return pairs


def cmd_check(args):
    proj = resolve_project(args.project)
    shots = proj["shots"]
    fps = proj.get("meta", {}).get("fps", 24) or 24
    warnings = []
    if not shots:
        print("⚠️ 项目里还没有镜头。先导入分镜：shots import --file <分镜.json> --scene 1")
        return
    seen = set()
    name_counts = {}
    loc_counts = {}
    for shot in shots:
        sid = shot.get("id", "?")
        if sid in seen:
            warnings.append(f"{sid} 镜号重复")
        seen.add(sid)
        action = shot.get("action", "")
        if not action.strip():
            warnings.append(f"{sid} 缺少画面内容（action）")
        duration = float(shot.get("duration", 0) or 0)
        if duration > 10:
            warnings.append(f"{sid} 时长 {duration:g} 秒：超过 10 秒，AI 视频单次生成可能放不下，考虑拆镜")
        elif duration < 1:
            warnings.append(f"{sid} 时长 {duration:g} 秒：过短，成片里几乎看不清，确认是否有意为之")
        if shot.get("status") == "已通过" and not shot.get("asset"):
            warnings.append(f"{sid} 状态是「已通过」但未登记成片素材（--asset）")
        if shot.get("status") == "待审" and not shot.get("asset"):
            warnings.append(f"{sid} 状态是「待审」但未登记待审素材（--asset）")

        names = {str(n).strip() for n in (shot.get("chars", []) or []) if str(n).strip()}
        speakers = set()
        for item in shot.get("dialogue", []) or []:
            speaker = str(item.get("speaker", "") or "").strip()
            if not speaker or speaker in SPEAKER_EXEMPT:
                continue
            speakers.add(speaker)
            if speaker not in names:
                have = "、".join(sorted(names)) or "空"
                warnings.append(f"{sid} 对白说话人「{speaker}」不在本镜 chars（{have}）里：是画外音就改用「画外」，否则补挂角色")
        for name in names | speakers:
            name_counts[name] = name_counts.get(name, 0) + 1
        loc = str(shot.get("loc", "") or "").strip()
        if loc:
            loc_counts[loc] = loc_counts.get(loc, 0) + 1

    for a, b in suspected_variants(name_counts):
        warnings.append(f"角色名疑似两种写法：「{a}」{name_counts[a]} 镜 与 「{b}」{name_counts[b]} 镜，建议全片统一")
    for a, b in suspected_variants(loc_counts):
        warnings.append(f"场景名疑似两种写法：「{a}」{loc_counts[a]} 镜 与 「{b}」{loc_counts[b]} 镜，建议全片统一")

    stats = project_stats(proj)
    print(f"检查完成：{stats['count']} 镜 · {fmt_sec(stats['total'])} · {fps} fps")
    if warnings:
        print(f"发现 {len(warnings)} 条提醒：")
        for item in warnings:
            print(f"  - {item}")
    else:
        print("✅ 未发现问题")


def fmt_tc(frames, fps):
    fps = int(fps) if int(fps) > 0 else 24
    frames = int(frames)
    ff = frames % fps
    total_seconds = frames // fps
    ss = total_seconds % 60
    mm = (total_seconds // 60) % 60
    hh = total_seconds // 3600
    return f"{hh:02d}:{mm:02d}:{ss:02d}:{ff:02d}"


def cmd_export(args):
    proj = resolve_project(args.project)
    meta = proj.get("meta", {})
    fps = int(meta.get("fps", 24) or 24)
    out = Path(args.out).expanduser() if args.out else None
    fmt = args.format
    if fmt is None:
        fmt = "csv" if (out and out.suffix.lower() == ".csv") else "md"

    shots = list(proj["shots"])
    note = ""
    if args.kind == "timeline":
        if args.only_approved:
            shots = [s for s in shots if s.get("status") == "已通过"]
            note = "仅已通过"
        elif not args.include_discarded:
            shots = [s for s in shots if s.get("status") != "暂弃"]
            note = "不含暂弃镜头"
        if args.only_approved and args.include_discarded:
            pass
    if not shots:
        if args.kind == "timeline" and args.only_approved:
            die("还没有状态为「已通过」的镜头，无法导出仅已通过的剪辑表。")
        die("没有可导出的镜头。")

    title = "剪辑时间线表" if args.kind == "timeline" else "分镜表"
    total = round(sum(float(s.get("duration", 0) or 0) for s in shots), 2)

    if args.kind == "timeline":
        headers = ["镜号", "场次", "景别", "运镜", "时长(秒)", "入点", "出点", "画面内容", "对白", "状态", "采用素材"]
        rows = []
        cursor = 0
        for shot in shots:
            frames = int(round(float(shot.get("duration", 0) or 0) * fps))
            start_tc = fmt_tc(cursor, fps)
            cursor += frames
            end_tc = fmt_tc(cursor, fps)
            rows.append([
                shot.get("id", ""),
                shot.get("scene", ""),
                shot.get("size", ""),
                shot.get("camera", ""),
                f"{float(shot.get('duration', 0)):g}",
                start_tc,
                end_tc,
                shot.get("action", ""),
                dialogue_text(shot),
                shot.get("status", ""),
                shot.get("asset", ""),
            ])
    else:
        headers = ["镜号", "场次", "景别", "运镜", "时长(秒)", "画面内容", "对白", "音效/音乐", "角色", "场景", "转场", "状态", "采用素材", "备注"]
        rows = [
            [
                shot.get("id", ""),
                shot.get("scene", ""),
                shot.get("size", ""),
                shot.get("camera", ""),
                f"{float(shot.get('duration', 0)):g}",
                shot.get("action", ""),
                dialogue_text(shot),
                shot.get("sfx", ""),
                "、".join(shot.get("chars", []) or []),
                shot.get("loc", ""),
                shot.get("transition", ""),
                shot.get("status", ""),
                shot.get("asset", ""),
                shot.get("note", ""),
            ]
            for shot in shots
        ]

    if fmt == "csv":
        buffer = io.StringIO()
        writer = csv.writer(buffer, lineterminator="\r\n")
        writer.writerow(headers)
        writer.writerows(rows)
        content = buffer.getvalue()
        encoding = "utf-8-sig"
    else:
        subtitle_bits = [
            f"《{proj.get('name', '')}》{title}",
            str(meta.get("format", "") or "").strip(),
            f"{meta.get('aspect', '')} · {fps} fps".strip(" ·"),
            f"共 {len(shots)} 镜 · 总时长 {duration_text(total)}",
            f"导出 {datetime.now().strftime('%Y-%m-%d %H:%M')}",
        ]
        subtitle = " · ".join(bit for bit in subtitle_bits if bit)
        if note:
            subtitle += f" · {note}"
        content = f"# 《{proj.get('name', '')}》{title}\n\n> {subtitle}\n\n" + md_table(headers, rows) + "\n"
        encoding = "utf-8"

    if out:
        out = out.resolve()
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(content, encoding=encoding)
        print(f"✅ 已导出{title}：{out}")
        print(f"   {len(shots)} 镜 · 总时长 {duration_text(total)} · 按 {fps} fps 计时间码")
    else:
        sys.stdout.write(content)


# ---------------------------------------------------------------- 参数解析

def build_parser():
    parser = argparse.ArgumentParser(
        prog="shotctl",
        description="片场管家：AI 电影的分镜拆解、镜头台账与剪辑表导出。用 --project <slug> 指定项目，缺省用当前项目。",
    )
    sub = parser.add_subparsers(dest="cmd", metavar="<命令>")
    sub.required = True

    p = sub.add_parser("init", help="新建一个电影项目并设为当前项目")
    p.add_argument("name", help="片名")
    p.add_argument("--slug", help="项目目录名（缺省由片名生成）")
    p.add_argument("--preset", choices=list(PRESETS), default="cinema", help="规格预设：cinema=2.39:1/24fps（默认），flat=1.85:1，16:9，9:16")
    p.add_argument("--aspect", help="画幅，覆盖预设，如 2.39:1、2:1、4:3")
    p.add_argument("--fps", type=int, help="帧率，覆盖预设")
    p.add_argument("--format", help="片种标签，缺省按预设，如「院线真人电影」")
    p.add_argument("--desc", help="一句话梗概（logline）")
    p.add_argument("--style", help="影像基调，如：低饱和、胶片颗粒、自然光")
    p.add_argument("--dir", help="项目存放的父目录（缺省 ~/.shotctl/projects/<slug>）")
    p.set_defaults(func=cmd_init)

    p = sub.add_parser("list", help="列出所有项目")
    p.set_defaults(func=cmd_list)

    p = sub.add_parser("use", help="切换当前项目")
    p.add_argument("slug", help="项目 slug 或片名")
    p.set_defaults(func=cmd_use)

    p = sub.add_parser("info", help="查看项目概况与统计")
    p.add_argument("--json", action="store_true", help="输出完整项目 JSON")
    p.set_defaults(func=cmd_info)

    shots = sub.add_parser("shots", help="镜头列表（只读）")
    shots_sub = shots.add_subparsers(dest="shots_cmd", metavar="<子命令>")
    shots_sub.required = True

    p = shots_sub.add_parser("list", help="列出镜头（支持筛选）")
    p.add_argument("--scene", type=int, help="只看某一场")
    p.add_argument("--status", action="append", choices=list(STATUSES), help="只看某状态，可重复")
    p.add_argument("--pending", action="store_true", help="只看未完成：待生成 / 待审 / 需重抽")
    p.add_argument("--char", help="只看含某角色的镜头，如 --char 沈默")
    p.add_argument("--loc", help="只看某场景的镜头，如 --loc 老屋堂屋")
    p.add_argument("--brief", action="store_true", help="精简列：镜号/场/景别/运镜/时长/状态/画面")
    p.add_argument("--json", action="store_true", help="输出 JSON（完整字段）")
    p.set_defaults(func=cmd_shots_list)

    p = shots_sub.add_parser("renumber", help="重排镜号（删镜后补回连续编号）")
    p.add_argument("--scene", type=int, help="只重排某一场（缺省为全部场次）")
    p.add_argument("--dry-run", action="store_true", help="只看将要怎么改，不写入")
    p.set_defaults(func=cmd_shots_renumber)

    p = shots_sub.add_parser("removed", help="查看归档里已移出镜头表的镜头（removed-shots.json）")
    p.add_argument("--json", action="store_true", help="输出归档文件完整 JSON")
    p.set_defaults(func=cmd_shots_removed)

    p = shots_sub.add_parser("restore", help="把归档里的镜头恢复到镜头表")
    p.add_argument("id", help="归档里的镜号，如 S01-02")
    p.set_defaults(func=cmd_shots_restore)

    p = shots_sub.add_parser("import", help="从 JSON 文件导入某一场的分镜（--replace-scene 时旧镜头会归档）")
    p.add_argument("--file", required=True, help="分镜 JSON 文件（- 表示从标准输入读）")
    p.add_argument("--scene", type=int, help="场次（JSON 里带 scene 时可省略）")
    p.add_argument("--replace-scene", action="store_true", help="替换该场已有镜头（重拆时用）")
    p.set_defaults(func=cmd_shots_import)

    shot = sub.add_parser("shot", help="单个镜头操作：add / set / del")
    shot_sub = shot.add_subparsers(dest="shot_cmd", metavar="<子命令>")
    shot_sub.required = True

    p = shot_sub.add_parser("add", help="追加单个镜头")
    p.add_argument("--scene", type=int, default=1, help="场次（默认 1）")
    p.add_argument("--size", help="景别")
    p.add_argument("--camera", help="运镜（默认 固定）")
    p.add_argument("--dur", type=float, help="时长（秒）")
    p.add_argument("--action", required=True, help="画面内容 / 动作")
    p.add_argument("--chars", help="角色，逗号分隔")
    p.add_argument("--loc", help="场景名")
    p.add_argument("--dialogue", action="append", help='对白，可重复：--dialogue "沈默：台词"')
    p.add_argument("--sfx", help="音效 / 音乐")
    p.add_argument("--transition", help="转场（默认 硬切）")
    p.add_argument("--note", help="备注")
    p.add_argument("--status", choices=list(STATUSES), help="状态（默认 待生成）")
    p.add_argument("--asset", help="成片素材文件名")
    p.set_defaults(func=cmd_shot_add)

    p = shot_sub.add_parser("set", help="修改某个字段")
    p.add_argument("id", help="镜号，如 S01-03")
    p.add_argument("--size", help="景别")
    p.add_argument("--camera", help="运镜")
    p.add_argument("--dur", type=float, help="时长（秒）")
    p.add_argument("--action", help="画面内容")
    p.add_argument("--chars", help='角色，逗号分隔；传 "" 清空')
    p.add_argument("--loc", help="场景名")
    p.add_argument("--dialogue", action="append", help='对白，可重复；传 "" 清空：--dialogue "沈默：台词"')
    p.add_argument("--sfx", help="音效 / 音乐")
    p.add_argument("--transition", help="转场")
    p.add_argument("--note", help="备注")
    p.add_argument("--asset", help='成片素材文件名；传 "" 清空')
    p.add_argument("--status", choices=list(STATUSES), help="状态")
    p.set_defaults(func=cmd_shot_set)

    p = shot_sub.add_parser("del", help="把镜头移出镜头表（原件归档到 removed-shots.json，需 --yes）")
    p.add_argument("id", help="镜号")
    p.add_argument("--yes", action="store_true", help="确认移出（原件仍会归档，可用 shots restore 恢复）")
    p.set_defaults(func=cmd_shot_del)

    p = sub.add_parser("status", help="推进镜头状态 / 登记成片素材")
    p.add_argument("id", help="镜号，如 S01-03")
    p.add_argument("to", nargs="?", choices=list(STATUSES), help="新状态")
    p.add_argument("--asset", help="成片素材文件名")
    p.set_defaults(func=cmd_status)

    p = sub.add_parser("check", help="检查台账完整性、跨镜一致性并给出提醒")
    p.set_defaults(func=cmd_check)

    p = sub.add_parser("undo", help="撤销上一次写操作（回滚一份快照，最多 10 步）")
    p.set_defaults(func=cmd_undo)

    project = sub.add_parser("project", help="项目迁移：导出 / 导入整个项目")
    project_sub = project.add_subparsers(dest="project_cmd", metavar="<子命令>")
    project_sub.required = True

    p = project_sub.add_parser("export", help="把整个项目导出成一个 JSON 文件（备份 / 交给搭档）")
    p.add_argument("--out", help="输出文件（缺省打印到标准输出）")
    p.set_defaults(func=cmd_project_export)

    p = project_sub.add_parser("import", help="从导出的 JSON 文件导入为一个新项目")
    p.add_argument("file", help="导出的项目 JSON 文件")
    p.add_argument("--name", help="新项目片名（缺省用文件里的片名）")
    p.add_argument("--slug", help="项目目录名（缺省由片名生成）")
    p.add_argument("--dir", help="项目存放的父目录（缺省 ~/.shotctl/projects/<slug>）")
    p.set_defaults(func=cmd_project_import)

    p = sub.add_parser("export", help="导出剪辑时间线表 / 分镜表")
    p.add_argument("kind", choices=["timeline", "board"], help="timeline=剪辑时间线表，board=分镜表")
    p.add_argument("--out", help="输出文件（.md 或 .csv，按扩展名定格式）")
    p.add_argument("--format", choices=["md", "csv"], help="不写 --out 时指定格式（默认 md）")
    p.add_argument("--only-approved", action="store_true", help="timeline 只导出「已通过」的镜头")
    p.add_argument("--include-discarded", action="store_true", help="timeline 包含「暂弃」镜头（默认不含）")
    p.set_defaults(func=cmd_export)

    return parser


def extract_project(argv):
    """把任意位置的 --project / -p 提出来，其余参数交给 argparse。"""
    rest = []
    project = None
    idx = 0
    while idx < len(argv):
        arg = argv[idx]
        if arg in ("--project", "-p") and idx + 1 < len(argv):
            project = argv[idx + 1]
            idx += 2
            continue
        if arg.startswith("--project="):
            project = arg.split("=", 1)[1]
            idx += 1
            continue
        rest.append(arg)
        idx += 1
    if project is None:
        project = os.environ.get("SHOTCTL_PROJECT") or None
    return rest, project


def main(argv=None):
    reconfigure_stdio()
    argv = list(sys.argv[1:] if argv is None else argv)
    rest, project_arg = extract_project(argv)
    parser = build_parser()
    args = parser.parse_args(rest)
    args.project = project_arg
    args.func(args)


if __name__ == "__main__":
    main()
