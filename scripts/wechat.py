#!/usr/bin/env python3
"""Build, validate, preview, and package WeChat sticker submission assets.

Every measurable platform rule is loaded from references/wechat-spec.json.
Unconfirmed fields remain warnings for manual review; this script does not
invent submission assets that are absent from the verified specification.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import tempfile
from html import escape
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PIL import Image, ImageColor, ImageDraw, ImageFont

import image as sticker_image


DEFAULT_SPEC = Path(__file__).resolve().parent.parent / "references" / "wechat-spec.json"


@dataclass(frozen=True)
class AssetRule:
    width: int
    height: int
    max_bytes: int
    formats: tuple[str, ...]
    alpha: bool | None = None


def load_json(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"JSON根节点必须是对象：{path}")
    return data


def rule_from_spec(spec: dict[str, Any], key: str) -> AssetRule:
    raw = spec[key]
    return AssetRule(
        width=int(raw["width"]),
        height=int(raw["height"]),
        max_bytes=int(raw["max_bytes"]),
        formats=tuple(str(item).upper() for item in raw["formats"]),
        alpha=raw.get("alpha"),
    )


def resolve(project_path: Path, value: str) -> Path:
    path = Path(value).expanduser()
    return path if path.is_absolute() else (project_path.parent / path).resolve()


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def safe_name(value: str) -> str:
    cleaned = re.sub(r"[^0-9A-Za-z\u4e00-\u9fff_-]+", "-", value).strip("-")
    return cleaned or "wechat-stickers"


def text_len(value: Any) -> int:
    return len(str(value or "").strip())


def validate_project(project: dict[str, Any], spec: dict[str, Any]) -> dict[str, list[str]]:
    failures: list[str] = []
    warnings: list[str] = []
    pack = project.get("pack") or {}
    stickers = project.get("stickers") or []
    copy_spec = spec["copy"]
    count_spec = spec["album"]["sticker_count"]

    if pack.get("mode") not in {"static", "dynamic"}:
        failures.append("pack.mode必须是 static 或 dynamic")
    for field, label, limit_key in (
        ("name", "专辑名称", "album_name_max_chars"),
        ("intro", "专辑介绍", "album_intro_max_chars"),
        ("copyright", "版权信息", "copyright_max_chars"),
    ):
        value = str(pack.get(field, "")).strip()
        limit = int(copy_spec[limit_key])
        if not value:
            failures.append(f"{label}不能为空")
        elif len(value) > limit:
            failures.append(f"{label}{len(value)}字，超过{limit}字")

    if not isinstance(stickers, list):
        failures.append("stickers必须是数组")
        stickers = []
    count = len(stickers)
    if not int(count_spec["min"]) <= count <= int(count_spec["max"]):
        failures.append(f"表情数量为{count}，要求{count_spec['min']}～{count_spec['max']}张")

    ids: set[str] = set()
    for index, item in enumerate(stickers, start=1):
        if not isinstance(item, dict):
            failures.append(f"第{index}个表情配置不是对象")
            continue
        item_id = str(item.get("id", "")).strip()
        if not item_id:
            failures.append(f"第{index}个表情缺少id")
        elif item_id in ids:
            failures.append(f"表情id重复：{item_id}")
        ids.add(item_id)
        meaning = str(item.get("meaning", "")).strip()
        if not meaning:
            failures.append(f"{item_id or index}缺少含义词")
        elif len(meaning) > int(copy_spec["meaning_max_chars"]):
            failures.append(
                f"{item_id or index}含义词“{meaning}”超过{copy_spec['meaning_max_chars']}字"
            )
        if not str(item.get("source", "")).strip():
            failures.append(f"{item_id or index}缺少source")

    wechat = project.get("wechat") or {}
    if wechat.get("reward_enabled"):
        line = str(wechat.get("reward_line", "")).strip()
        rule = spec["reward"]["line_chars"]
        if not int(rule["min"]) <= len(line) <= int(rule["max"]):
            failures.append(f"赞赏引导语为{len(line)}字，要求{rule['min']}～{rule['max']}字")

    # User-authored fields below are copied into public text files.
    public_text = [pack.get(k, "") for k in ("name", "intro", "copyright")]
    if wechat.get("reward_enabled"):
        public_text.extend(wechat.get(k, "") for k in ("reward_line", "reward_thanks"))
    for item in stickers:
        if isinstance(item, dict):
            public_text.extend(item.get(k, "") for k in ("caption", "meaning"))
    metadata = project.get("ai_provenance") or {}
    for key in ("generated", "tool", "date", "source_files_preserved"):
        if key in metadata:
            public_text.append(metadata[key])
    path_pattern = r"(?:(?<![A-Za-z0-9])[A-Za-z]:[\\/]|\\\\[^\\]+\\|(?<![A-Za-z0-9/:])/(?!/)[^\s/]+/)"
    for value in public_text:
        if not isinstance(value, (str, bool)) or re.search(path_pattern, str(value)):
            failures.append("公开文案或来源字段含本机路径或非标量值；请改用展示文字。")
            break

    for key, value in (spec.get("unconfirmed") or {}).items():
        if key != "note" and value:
            warnings.append(f"官方要求待投稿页确认：{key}")
    return {"failures": failures, "warnings": warnings}


def load_source(project_path: Path, value: str) -> Image.Image:
    path = resolve(project_path, value)
    if not path.exists():
        raise FileNotFoundError(f"素材不存在：{path}")
    return Image.open(path)


def transparent_asset(source: Image.Image, rule: AssetRule, content_fraction: float) -> Image.Image:
    cleaned, _ = sticker_image.extract_alpha(source)
    bbox = cleaned.getchannel("A").point(lambda value: 255 if value > 16 else 0).getbbox()
    canvas = Image.new("RGBA", (rule.width, rule.height), (0, 0, 0, 0))
    if bbox is None:
        return canvas
    crop = cleaned.crop(bbox)
    target_w = max(1, round(rule.width * content_fraction))
    target_h = max(1, round(rule.height * content_fraction))
    crop.thumbnail((target_w, target_h), Image.Resampling.LANCZOS)
    canvas.alpha_composite(crop, ((rule.width - crop.width) // 2, (rule.height - crop.height) // 2))
    return canvas


def opaque_asset(
    source: Image.Image,
    rule: AssetRule,
    background: str,
    content_fraction: float = 0.78,
) -> Image.Image:
    rgb = ImageColor.getrgb(background)
    if max(rgb) - min(rgb) < 12 and sum(rgb) / 3 > 238:
        raise ValueError("详情页/赞赏图背景不应接近白色")
    rgba = source.convert("RGBA")
    if rgba.getchannel("A").getextrema()[0] == 255:
        # A fully composed opaque scene (for example a generated banner) must
        # keep its background. Scale to cover and crop centrally instead of
        # treating the scene edges as a removable key colour.
        scene = rgba.convert("RGB")
        scale = max(rule.width / scene.width, rule.height / scene.height)
        resized = scene.resize(
            (max(1, round(scene.width * scale)), max(1, round(scene.height * scale))),
            Image.Resampling.LANCZOS,
        )
        left = max(0, (resized.width - rule.width) // 2)
        top = max(0, (resized.height - rule.height) // 2)
        return resized.crop((left, top, left + rule.width, top + rule.height))
    cleaned, _ = sticker_image.extract_alpha(source)
    bbox = cleaned.getchannel("A").point(lambda value: 255 if value > 16 else 0).getbbox()
    canvas = Image.new("RGB", (rule.width, rule.height), rgb)
    if bbox is None:
        return canvas
    crop = cleaned.crop(bbox)
    crop.thumbnail(
        (max(1, round(rule.width * content_fraction)), max(1, round(rule.height * content_fraction))),
        Image.Resampling.LANCZOS,
    )
    canvas.paste(crop, ((rule.width - crop.width) // 2, (rule.height - crop.height) // 2), crop)
    return canvas


def save_asset(
    image: Image.Image,
    path: Path,
    fmt: str = "PNG",
    max_bytes: int | None = None,
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(path, format=fmt, optimize=True)
    if fmt.upper() != "PNG" or max_bytes is None or path.stat().st_size <= max_bytes:
        return
    # Generated opaque scenes can exceed WeChat's PNG limit even after normal
    # lossless optimization. Reduce the colour table only when required and
    # stop at the highest colour count that satisfies the configured rule.
    method = Image.Quantize.FASTOCTREE if image.mode == "RGBA" else Image.Quantize.MEDIANCUT
    for colours in (256, 192, 128, 96, 64):
        compressed = image.quantize(colors=colours, method=method)
        compressed.save(path, format="PNG", optimize=True)
        if path.stat().st_size <= max_bytes:
            break


def inspect_file(path: Path, rule: AssetRule, label: str, *, animated: bool | None = None) -> dict[str, Any]:
    failures: list[str] = []
    warnings: list[str] = []
    if not path.exists():
        return {"label": label, "file": str(path), "failures": ["文件不存在"], "warnings": []}
    try:
        with Image.open(path) as opened:
            fmt = str(opened.format or "").upper()
            size = opened.size
            frame_count = int(getattr(opened, "n_frames", 1))
            loop = opened.info.get("loop")
            opened.seek(0)
            rgba = opened.convert("RGBA")
    except Exception as exc:
        return {"label": label, "file": str(path), "failures": [f"无法读取：{exc}"], "warnings": []}
    file_bytes = path.stat().st_size
    alpha = rgba.getchannel("A")
    extrema = alpha.getextrema()
    if size != (rule.width, rule.height):
        failures.append(f"尺寸{size}，应为{rule.width}×{rule.height}")
    if fmt not in rule.formats:
        failures.append(f"格式{fmt or '未知'}，允许{','.join(rule.formats)}")
    if file_bytes > rule.max_bytes:
        failures.append(f"{file_bytes}字节，超过{rule.max_bytes}")
    if rule.alpha is True and extrema[0] > 0:
        failures.append("需要透明背景，但没有透明像素")
    if rule.alpha is False and extrema[0] < 255:
        failures.append("要求非透明背景")
    if animated is True:
        if frame_count < 2:
            failures.append("动态表情少于2帧")
        if loop not in (0, "0"):
            failures.append("动态GIF未设置无限循环")
    if animated is False and frame_count > 1:
        failures.append("静态专辑中出现多帧文件")
    return {
        "label": label,
        "file": str(path),
        "format": fmt,
        "size": list(size),
        "bytes": file_bytes,
        "frames": frame_count,
        "alpha_extrema": list(extrema),
        "failures": failures,
        "warnings": warnings,
    }


def expected_paths(project: dict[str, Any], output_dir: Path) -> dict[str, Any]:
    mode = project["pack"]["mode"]
    suffix = ".gif" if mode == "dynamic" else ".png"
    stickers = [output_dir / "submit" / "表情图" / f"{index:02d}{suffix}" for index in range(1, len(project["stickers"]) + 1)]
    assets: dict[str, Path] = {
        "banner": output_dir / "submit" / "详情页横幅.png",
        "cover": output_dir / "submit" / "表情封面图.png",
        "chat_icon": output_dir / "submit" / "聊天页图标.png",
    }
    if (project.get("wechat") or {}).get("reward_enabled"):
        assets["reward_guide"] = output_dir / "submit" / "赞赏引导图.png"
        assets["reward_thanks"] = output_dir / "submit" / "赞赏致谢图.png"
    return {"stickers": stickers, "assets": assets}


def validate_output(project: dict[str, Any], spec: dict[str, Any], output_dir: Path) -> dict[str, Any]:
    base = validate_project(project, spec)
    failures = list(base["failures"])
    warnings = list(base["warnings"])
    paths = expected_paths(project, output_dir)
    sticker_rule = AssetRule(
        int(spec["sticker"]["width"]),
        int(spec["sticker"]["height"]),
        int(spec["sticker"]["max_bytes"]),
        tuple(
            str(item).upper()
            for item in spec["sticker"][
                "animated_formats" if project["pack"]["mode"] == "dynamic" else "static_formats"
            ]
        ),
        None,
    )
    reports: list[dict[str, Any]] = []
    sticker_dir = output_dir / "submit" / "表情图"
    actual_stickers = sorted(path for path in sticker_dir.glob("*") if path.is_file())
    if len(actual_stickers) != len(paths["stickers"]):
        failures.append(
            f"输出表情图数量为{len(actual_stickers)}，项目配置为{len(paths['stickers'])}"
        )
    for index, path in enumerate(paths["stickers"], start=1):
        report = inspect_file(
            path,
            sticker_rule,
            f"表情图{index:02d}",
            animated=project["pack"]["mode"] == "dynamic",
        )
        reports.append(report)
    for name, path in paths["assets"].items():
        spec_key = name
        if name.startswith("reward_"):
            raw = spec["reward"][name.removeprefix("reward_")]
            rule = AssetRule(
                int(raw["width"]), int(raw["height"]), int(raw["max_bytes"]),
                tuple(str(item).upper() for item in raw["formats"]), raw.get("alpha")
            )
        else:
            rule = rule_from_spec(spec, spec_key)
        reports.append(inspect_file(path, rule, name))
    for report in reports:
        report["file"] = Path(report["file"]).relative_to(output_dir).as_posix()
        failures.extend(f"{report['label']}：{message}" for message in report["failures"])
        warnings.extend(f"{report['label']}：{message}" for message in report["warnings"])
    return {
        "ok": not failures,
        "verified_on": spec.get("verified_on"),
        "failures": failures,
        "warnings": warnings,
        "files": reports,
    }


def make_preview(project: dict[str, Any], output_dir: Path, paths: dict[str, Any]) -> None:
    stickers = paths["stickers"]
    tile = 180
    columns = min(4, max(1, len(stickers)))
    rows = (len(stickers) + columns - 1) // columns
    header = 96
    canvas = Image.new("RGB", (columns * tile, header + rows * tile), "#E8EBEF")
    draw = ImageDraw.Draw(canvas)
    try:
        font = ImageFont.truetype(str(sticker_image.find_cjk_font()), 30)
    except FileNotFoundError:
        font = ImageFont.load_default()
    draw.text((24, 20), f"{project['pack']['name']}  ·  {len(stickers)}张", fill="#252A30", font=font)
    for index, path in enumerate(stickers):
        with Image.open(path) as opened:
            opened.seek(0)
            sticker = opened.convert("RGBA").resize((tile, tile), Image.Resampling.LANCZOS)
        cell = Image.new("RGB", (tile, tile), "#F7F8FA" if index % 2 == 0 else "#D8DDE3")
        cell.paste(sticker, (0, 0), sticker)
        canvas.paste(cell, ((index % columns) * tile, header + (index // columns) * tile))
    canvas.save(output_dir / "预览.png", format="PNG", optimize=True)
    cards = "\n".join(
        f'<figure><img src="submit/表情图/{path.name}"><figcaption>{escape(str(item.get("meaning", "")))}</figcaption></figure>'
        for path, item in zip(stickers, project["stickers"])
    )
    html = f"""<!doctype html><meta charset=\"utf-8\"><title>{escape(project['pack']['name'])}</title>
<style>body{{font-family:system-ui;margin:24px;background:#eef1f4;color:#222}}main{{display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:16px}}figure{{margin:0;background:white;padding:12px;border-radius:12px;text-align:center}}img{{width:120px;height:120px;object-fit:contain;background:repeating-conic-gradient(#eee 0 25%,#fff 0 50%) 50%/16px 16px}}figcaption{{margin-top:8px}}</style>
<h1>{escape(project['pack']['name'])}</h1><main>{cards}</main>"""
    (output_dir / "预览.html").write_text(html, encoding="utf-8")


def write_docs(project: dict[str, Any], spec: dict[str, Any], output_dir: Path, report: dict[str, Any]) -> None:
    pack = project["pack"]
    wechat = project.get("wechat") or {}
    copy_lines = [
        "# 上架文案",
        "",
        f"- 专辑名称：{pack['name']}",
        f"- 专辑介绍：{pack['intro']}",
        f"- 版权信息：{pack['copyright']}",
        f"- 表情类型：{'dynamic' if pack['mode'] == 'dynamic' else 'static'}",
        f"- 赞赏引导语：{wechat.get('reward_line', '') if wechat.get('reward_enabled') else '未启用'}",
        f"- 赞赏致谢文案：{wechat.get('reward_thanks', '') if wechat.get('reward_enabled') else '未启用'}",
        "",
        "## 表情含义词",
        "",
    ]
    copy_lines.extend(
        f"{index}. {item['meaning']}  —  {item.get('caption', '')}"
        for index, item in enumerate(project["stickers"], start=1)
    )
    (output_dir / "上架文案.md").write_text("\n".join(copy_lines) + "\n", encoding="utf-8")

    unknown = [key for key, value in (spec.get("unconfirmed") or {}).items() if key != "note" and value]
    checklist = [
        "# 微信表情投稿清单",
        "",
        f"- 本地已实现的文件及文案检查：{'PASS' if report['ok'] else 'FAIL'}",
        "- [ ] 人工检查角色一致性、中文和动作含义",
        "- [ ] 人工检查缩小后的可读性与透明边缘",
        "- [ ] 确认原创权利、字体与其他素材授权",
        "- [ ] 在当前投稿页复核尺寸、格式和新增字段",
        "- [ ] 若平台提供AI生成内容声明入口，按实际来源声明",
        "- [ ] 用户自行登录微信表情开放平台并提交（本工具不自动投稿）",
        "",
        "## 待投稿页确认",
        "",
    ]
    checklist.extend(f"- [ ] {item}" for item in unknown)
    (output_dir / "投稿清单.md").write_text("\n".join(checklist) + "\n", encoding="utf-8")


def collect_provenance(project: dict[str, Any], project_path: Path) -> dict[str, Any]:
    source_values: list[str] = []
    for item in project.get("stickers") or []:
        if item.get("source"):
            source_values.append(str(item["source"]))
    for value in (project.get("assets") or {}).values():
        if isinstance(value, str) and not value.startswith("#"):
            source_values.append(value)
    seen: set[Path] = set()
    files: list[dict[str, Any]] = []
    for value in source_values:
        path = resolve(project_path, value)
        if path.exists() and path.is_file() and path not in seen:
            seen.add(path)
            files.append({"name": path.name, "sha256": sha256(path), "bytes": path.stat().st_size})
    metadata = project.get("ai_provenance") or {}
    public_fields = ("generated", "tool", "date", "source_files_preserved")
    return {
        "ai_provenance": {key: metadata[key] for key in public_fields if key in metadata},
        "source_files": files,
    }


def zip_output(output_dir: Path, archive: Path, paths: dict[str, Any]) -> None:
    members = [*paths["stickers"], *paths["assets"].values()]
    for name in ("上架文案.md", "投稿清单.md", "validation.json", "ai-source.json", "预览.png", "预览.html"):
        members.append(output_dir / name)
    with tempfile.NamedTemporaryFile(dir=output_dir, suffix=".tmp", delete=False) as tmp:
        pending = Path(tmp.name)
    try:
        with zipfile.ZipFile(pending, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
            for path in members:
                bundle.write(path, path.relative_to(output_dir).as_posix())
        pending.replace(archive)
    finally:
        pending.unlink(missing_ok=True)


def build(project_path: Path, output_dir: Path, spec_path: Path, overwrite: bool) -> dict[str, Any]:
    if output_dir.exists() and any(output_dir.iterdir()) and not overwrite:
        raise FileExistsError(f"输出目录非空；确认后使用 --overwrite：{output_dir}")
    output_dir.mkdir(parents=True, exist_ok=True)
    try:
        project = load_json(project_path)
        spec = load_json(spec_path)
        check = validate_project(project, spec)
        if check["failures"]:
            raise ValueError("\n".join(check["failures"]))
        return build_assets(project, project_path, output_dir, spec)
    except (ValueError, OSError) as exc:
        report = {"ok": False, "failures": [str(exc)], "warnings": [], "archive": None}
        (output_dir / "validation.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        (output_dir / "预览.html").write_text(
            '<!doctype html><meta charset="utf-8"><h1>本轮未完成</h1><pre>'
            + escape(str(exc)) + "</pre>", encoding="utf-8")
        return report


def build_assets(project: dict[str, Any], project_path: Path, output_dir: Path,
                 spec: dict[str, Any]) -> dict[str, Any]:
    paths = expected_paths(project, output_dir)
    mode = project["pack"]["mode"]
    for index, (item, destination) in enumerate(zip(project["stickers"], paths["stickers"]), start=1):
        source_path = resolve(project_path, str(item["source"]))
        if not source_path.exists():
            raise FileNotFoundError(f"第{index}张素材不存在：{source_path}")
        destination.parent.mkdir(parents=True, exist_ok=True)
        if mode == "dynamic":
            shutil.copyfile(source_path, destination)
        else:
            with Image.open(source_path) as opened:
                rgba = opened.convert("RGBA")
            rgba.save(destination, format="PNG", optimize=True)

    assets = project.get("assets") or {}
    base_source_value = assets.get("character_source") or project["stickers"][0]["source"]
    source_cover = load_source(project_path, assets.get("cover_source") or base_source_value)
    source_icon = load_source(project_path, assets.get("icon_source") or base_source_value)
    source_banner = load_source(project_path, assets.get("banner_source") or base_source_value)
    background = str(assets.get("background", "#D7B780"))
    cover_rule = rule_from_spec(spec, "cover")
    icon_rule = rule_from_spec(spec, "chat_icon")
    banner_rule = rule_from_spec(spec, "banner")
    save_asset(transparent_asset(source_cover, cover_rule, 0.82), paths["assets"]["cover"], max_bytes=cover_rule.max_bytes)
    save_asset(transparent_asset(source_icon, icon_rule, 0.88), paths["assets"]["chat_icon"], max_bytes=icon_rule.max_bytes)
    save_asset(opaque_asset(source_banner, banner_rule, background), paths["assets"]["banner"], max_bytes=banner_rule.max_bytes)

    if (project.get("wechat") or {}).get("reward_enabled"):
        for name in ("reward_guide", "reward_thanks"):
            source = load_source(project_path, assets.get(f"{name}_source") or base_source_value)
            raw = spec["reward"][name.removeprefix("reward_")]
            rule = AssetRule(
                int(raw["width"]), int(raw["height"]), int(raw["max_bytes"]),
                tuple(str(item).upper() for item in raw["formats"]), raw.get("alpha")
            )
            save_asset(opaque_asset(source, rule, background), paths["assets"][name], max_bytes=rule.max_bytes)

    report = validate_output(project, spec, output_dir)
    if not assets.get("character_source"):
        report["warnings"].append(
            "未提供无字角色素材，配套素材回退使用第一张表情；请人工检查横幅是否含文字。"
        )
    (output_dir / "validation.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (output_dir / "ai-source.json").write_text(
        json.dumps(collect_provenance(project, project_path), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    make_preview(project, output_dir, paths)
    write_docs(project, spec, output_dir, report)
    archive = output_dir / f"{safe_name(project['pack']['name'])}-微信投稿素材.zip"
    report["preview"] = str((output_dir / "预览.png").resolve())
    report["archive"] = None
    if not report["ok"]:
        return report
    zip_output(output_dir, archive, paths)
    report["archive"] = str(archive.resolve())
    return report


def self_test(output_dir: Path) -> dict[str, Any]:
    output_dir.mkdir(parents=True, exist_ok=True)
    sources = output_dir / "sources"
    sources.mkdir(parents=True, exist_ok=True)
    font = sticker_image.find_cjk_font()
    captions = ["收到", "好的", "加油", "等等", "晚安", "谢谢", "走起", "笑死"]
    sticker_entries: list[dict[str, Any]] = []
    for index, caption in enumerate(captions, start=1):
        art = sticker_image.draw_test_mascot(720, variant=index)
        prepared, _ = sticker_image.prepare_static(art, caption=caption, font_path=font)
        path = sources / f"{index:02d}.png"
        prepared.save(path, format="PNG", optimize=True)
        sticker_entries.append(
            {"id": f"{index:02d}", "caption": caption, "meaning": caption[:4], "action": "测试", "source": f"sources/{path.name}"}
        )
    character = sticker_image.draw_test_mascot(720, variant=0)
    character_path = output_dir / "character.png"
    character.save(character_path, format="PNG", optimize=True)
    project = {
        "version": 1,
        "pack": {"name": "云猫日常", "mode": "static", "intro": "用于验证静态微信表情完整工作流。", "copyright": "原创测试"},
        "character": {"references": ["character.png"], "identity_notes": ["浅色毛发、复杂轮廓"]},
        "stickers": sticker_entries,
        "assets": {"character_source": "character.png", "background": "#D7B780"},
        "wechat": {"reward_enabled": True, "reward_line": "谢谢你的支持"},
        "ai_provenance": {"generated": False, "tool": "Pillow scripted test art", "date": "", "source_files_preserved": True},
    }
    project_path = output_dir / "project.json"
    project_path.write_text(json.dumps(project, ensure_ascii=False, indent=2), encoding="utf-8")
    package_dir = output_dir / "package"
    first = build(project_path, package_dir, DEFAULT_SPEC, overwrite=True)
    if not first["ok"]:
        raise AssertionError(first)

    stable_before = {
        path.name: sha256(path)
        for path in sorted((package_dir / "submit" / "表情图").glob("*.png"))
        if path.name != "03.png"
    }
    changed = sticker_image.draw_test_mascot(720, variant=11)
    changed_prepared, _ = sticker_image.prepare_static(changed, caption=captions[2], font_path=font)
    changed_prepared.save(sources / "03.png", format="PNG", optimize=True)
    second = build(project_path, package_dir, DEFAULT_SPEC, overwrite=True)
    stable_after = {
        path.name: sha256(path)
        for path in sorted((package_dir / "submit" / "表情图").glob("*.png"))
        if path.name != "03.png"
    }
    if stable_before != stable_after:
        raise AssertionError("单张修改影响了其他表情文件")
    with zipfile.ZipFile(second["archive"]) as bundle:
        zip_names = bundle.namelist()
    return {
        "ok": second["ok"],
        "sticker_count": len(captions),
        "single_item_isolation": True,
        "zip_entries": len(zip_names),
        "warnings": second["warnings"],
        "package_dir": str(package_dir.resolve()),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    build_parser = sub.add_parser("build", help="生成投稿素材、预览、清单和ZIP")
    build_parser.add_argument("project", type=Path)
    build_parser.add_argument("output_dir", type=Path)
    build_parser.add_argument("--spec", type=Path, default=DEFAULT_SPEC)
    build_parser.add_argument("--overwrite", action="store_true")
    check_parser = sub.add_parser("check", help="按规格复核已生成的投稿目录")
    check_parser.add_argument("project", type=Path)
    check_parser.add_argument("output_dir", type=Path)
    check_parser.add_argument("--spec", type=Path, default=DEFAULT_SPEC)
    self_parser = sub.add_parser("self-test", help="用原创脚本测试素材跑通静态闭环")
    self_parser.add_argument("output_dir", type=Path)
    args = parser.parse_args()
    try:
        if args.command == "build":
            report = build(args.project.resolve(), args.output_dir.resolve(), args.spec.resolve(), args.overwrite)
        elif args.command == "check":
            report = validate_output(load_json(args.project), load_json(args.spec), args.output_dir)
        else:
            report = self_test(args.output_dir.resolve())
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if report.get("ok") else 2
    except (FileNotFoundError, FileExistsError, ValueError, OSError, AssertionError, zipfile.BadZipFile) as exc:
        parser.exit(2, f"错误：{exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())
