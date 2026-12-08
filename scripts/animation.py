#!/usr/bin/env python3
"""Minimal GIF animation workflow for lucius-sticker.

Supports only two useful paths: light motion from one transparent image, and
GIF assembly from user-provided keyframes. Keyframes use one shared coordinate
system, crop, scale, and caption placement to avoid frame-to-frame jitter.
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

import image as sticker_image
import wechat as wechat_package


def parse_positive(value: str) -> int:
    number = int(value)
    if number <= 0:
        raise argparse.ArgumentTypeError("必须大于0")
    return number


def load_clean(path: Path, key_color: tuple[int, int, int] | None = None) -> Image.Image:
    if not path.exists():
        raise FileNotFoundError(f"帧素材不存在：{path}")
    with Image.open(path) as opened:
        image = opened.convert("RGBA")
    cleaned, _ = sticker_image.extract_alpha(image, key_color)
    return cleaned


def alpha_bbox(image: Image.Image) -> tuple[int, int, int, int] | None:
    return image.getchannel("A").point(lambda value: 255 if value > 16 else 0).getbbox()


def union_bbox(frames: list[Image.Image]) -> tuple[int, int, int, int]:
    if not frames:
        raise ValueError("没有动画帧")
    size = frames[0].size
    if any(frame.size != size for frame in frames):
        raise ValueError("连续关键帧必须使用相同画布尺寸，才能共享坐标")
    boxes = [box for box in (alpha_bbox(frame) for frame in frames) if box is not None]
    if not boxes:
        raise ValueError("所有动画帧都是空图")
    return (
        min(box[0] for box in boxes),
        min(box[1] for box in boxes),
        max(box[2] for box in boxes),
        max(box[3] for box in boxes),
    )


def normalize_shared(
    frames: list[Image.Image],
    *,
    size: int,
    caption: str | None,
    font_path: Path | None,
    content_fraction: float = 0.78,
) -> tuple[list[Image.Image], dict[str, Any]]:
    if not 0.5 <= content_fraction <= 0.95:
        raise ValueError("content_fraction必须在0.5到0.95之间")
    shared = union_bbox(frames)
    crop_width = shared[2] - shared[0]
    crop_height = shared[3] - shared[1]
    caption_height = round(size * 0.27) if caption else 0
    available_height = size - caption_height
    scale = min(size * content_fraction / crop_width, available_height * content_fraction / crop_height)
    width = max(1, round(crop_width * scale))
    height = max(1, round(crop_height * scale))
    x = (size - width) // 2
    y = (available_height - height) // 2
    output: list[Image.Image] = []
    for frame in frames:
        crop = frame.crop(shared).resize((width, height), Image.Resampling.LANCZOS)
        canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        canvas.alpha_composite(crop, (x, y))
        if caption:
            sticker_image.add_caption(
                canvas,
                caption,
                font_path or sticker_image.find_cjk_font(),
                caption_height,
                (58, 36, 27),
                (255, 255, 255),
            )
        output.append(canvas)
    return output, {
        "shared_source_bbox": list(shared),
        "shared_output_bbox": [x, y, x + width, y + height],
        "scale": scale,
        "content_fraction": content_fraction,
    }


def light_motion_frames(
    source: Image.Image,
    *,
    motion: str,
    count: int,
    size: int,
    caption: str | None,
    font_path: Path | None,
) -> list[Image.Image]:
    cleaned, _ = sticker_image.extract_alpha(source)
    caption_height = round(size * 0.27) if caption else 0
    base, _ = sticker_image.fit_static(cleaned, size, 0.72, caption_height)
    frames: list[Image.Image] = []
    for index in range(count):
        phase = 2 * math.pi * index / count
        if motion == "bounce":
            transformed = Image.new("RGBA", (size, size), (0, 0, 0, 0))
            transformed.alpha_composite(base, (0, round(-5 * (1 - math.cos(phase)) / 2)))
        elif motion == "sway":
            transformed = base.rotate(4.0 * math.sin(phase), resample=Image.Resampling.BICUBIC)
        elif motion == "pulse":
            factor = 1.0 + 0.025 * math.sin(phase)
            resized = base.resize((round(size * factor), round(size * factor)), Image.Resampling.LANCZOS)
            transformed = Image.new("RGBA", (size, size), (0, 0, 0, 0))
            transformed.alpha_composite(resized, ((size - resized.width) // 2, (size - resized.height) // 2))
        else:
            raise ValueError(f"不支持的轻动效果：{motion}")
        if caption:
            sticker_image.add_caption(
                transformed,
                caption,
                font_path or sticker_image.find_cjk_font(),
                caption_height,
                (58, 36, 27),
                (255, 255, 255),
            )
        frames.append(transformed)
    return frames


def encode_gif(
    frames: list[Image.Image],
    durations: list[int],
    output: Path,
    *,
    max_bytes: int,
    overwrite: bool,
) -> dict[str, Any]:
    if len(frames) < 2:
        raise ValueError("GIF至少需要2帧")
    if len(frames) != len(durations):
        raise ValueError("帧数与duration数量不一致")
    if output.exists() and not overwrite:
        raise FileExistsError(f"文件已存在；如需替换请加 --overwrite：{output}")
    output.parent.mkdir(parents=True, exist_ok=True)

    # A shared palette prevents color flicker; palette index 255 is reserved for transparency.
    width, height = frames[0].size
    key = (0, 255, 1)
    montage = Image.new("RGB", (width, height * len(frames)), key)
    composites: list[Image.Image] = []
    alphas: list[np.ndarray] = []
    for index, frame in enumerate(frames):
        rgba = frame.convert("RGBA")
        rgba_array = np.array(rgba)
        alpha_array = rgba_array[:, :, 3]
        rgb_array = rgba_array[:, :, :3].copy()
        # GIF transparency is binary. Preserve the foreground RGB on visible
        # antialiased pixels and key only transparent pixels, avoiding a colored halo.
        rgb_array[alpha_array < 96] = key
        composite = Image.fromarray(rgb_array)
        montage.paste(composite, (0, index * height))
        composites.append(composite)
        alphas.append(alpha_array)
    palette_source = montage.quantize(colors=255, method=Image.Quantize.MEDIANCUT)
    palette = palette_source.getpalette() or []
    palette = (palette + [0] * 768)[:768]
    palette[255 * 3 : 255 * 3 + 3] = list(key)
    indexed: list[Image.Image] = []
    for composite, alpha in zip(composites, alphas):
        quantized = composite.quantize(palette=palette_source, dither=Image.Dither.NONE)
        quantized.putpalette(palette)
        array = np.array(quantized, dtype=np.uint8)
        array[alpha < 96] = 255
        frame_p = Image.frombytes("P", (width, height), array.tobytes())
        frame_p.putpalette(palette)
        indexed.append(frame_p)
    indexed[0].save(
        output,
        format="GIF",
        save_all=True,
        append_images=indexed[1:],
        duration=durations,
        loop=0,
        transparency=255,
        disposal=2,
        optimize=False,
    )
    file_bytes = output.stat().st_size
    if file_bytes > max_bytes:
        output.unlink(missing_ok=True)
        raise ValueError(f"GIF为{file_bytes}字节，超过{max_bytes}字节；请减少帧数或简化画面")
    return {"file": str(output.resolve()), "bytes": file_bytes, "frames": len(indexed)}


def make_frame_preview(frames: list[Image.Image], output_dir: Path) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    for index, frame in enumerate(frames, start=1):
        frame.save(output_dir / f"frame-{index:02d}.png", format="PNG", optimize=True)
    columns = min(4, len(frames))
    rows = math.ceil(len(frames) / columns)
    tile = min(160, frames[0].width)
    sheet = Image.new("RGB", (columns * tile, rows * tile), "#E7EAEE")
    for index, frame in enumerate(frames):
        small = frame.resize((tile, tile), Image.Resampling.LANCZOS)
        cell = Image.new("RGB", (tile, tile), "#F8F9FA" if index % 2 == 0 else "#D8DDE2")
        cell.paste(small, (0, 0), small)
        sheet.paste(cell, ((index % columns) * tile, (index // columns) * tile))
    sheet.save(output_dir / "frames-preview.png", format="PNG", optimize=True)


def inspect_gif(
    path: Path,
    *,
    expected_size: int,
    max_bytes: int,
    preview_dir: Path | None = None,
) -> dict[str, Any]:
    failures: list[str] = []
    warnings: list[str] = []
    frames: list[Image.Image] = []
    durations: list[int] = []
    with Image.open(path) as gif:
        fmt = gif.format
        size = gif.size
        frame_count = int(getattr(gif, "n_frames", 1))
        loop = gif.info.get("loop")
        for index in range(frame_count):
            gif.seek(index)
            frames.append(gif.convert("RGBA"))
            durations.append(int(gif.info.get("duration", 0)))
    if fmt != "GIF":
        failures.append(f"格式为{fmt}，应为GIF")
    if size != (expected_size, expected_size):
        failures.append(f"尺寸为{size}，应为{expected_size}×{expected_size}")
    if frame_count < 2:
        failures.append("帧数少于2")
    if loop not in (0, "0"):
        failures.append("未设置无限循环")
    if path.stat().st_size > max_bytes:
        failures.append(f"文件超过{max_bytes}字节")
    if any(duration <= 0 for duration in durations):
        failures.append("存在无效帧时长")
    alpha_minima = [frame.getchannel("A").getextrema()[0] for frame in frames]
    if all(value > 0 for value in alpha_minima):
        failures.append("没有透明像素")
    fingerprints = {
        hashlib_sha(frame.tobytes())
        for frame in frames
    }
    if len(fingerprints) < 2:
        failures.append("所有帧内容相同")
    if preview_dir:
        make_frame_preview(frames, preview_dir)
    return {
        "ok": not failures,
        "file": str(path.resolve()),
        "size": list(size),
        "bytes": path.stat().st_size,
        "frames": frame_count,
        "durations_ms": durations,
        "loop": loop,
        "transparent": any(value == 0 for value in alpha_minima),
        "distinct_frames": len(fingerprints),
        "failures": failures,
        "warnings": warnings,
    }


def hashlib_sha(data: bytes) -> str:
    import hashlib

    return hashlib.sha256(data).hexdigest()


def load_keyframe_manifest(
    path: Path,
) -> tuple[list[Image.Image], list[int], str | None, tuple[int, int, int] | None, float]:
    data = json.loads(path.read_text(encoding="utf-8"))
    entries = data.get("frames")
    if not isinstance(entries, list) or len(entries) < 2:
        raise ValueError("manifest.frames必须包含至少2个关键帧")
    key_color = sticker_image.parse_color(data.get("key_color"))
    frames: list[Image.Image] = []
    durations: list[int] = []
    for index, entry in enumerate(entries, start=1):
        if not isinstance(entry, dict) or not entry.get("path"):
            raise ValueError(f"第{index}个关键帧缺少path")
        frame_path = Path(str(entry["path"])).expanduser()
        if not frame_path.is_absolute():
            frame_path = (path.parent / frame_path).resolve()
        frames.append(load_clean(frame_path, key_color))
        duration = int(entry.get("duration", data.get("duration", 100)))
        if duration <= 0:
            raise ValueError(f"第{index}个关键帧duration必须大于0")
        durations.append(duration)
    caption = str(data.get("caption", "")).strip() or None
    content_fraction = float(data.get("content_fraction", 0.78))
    return frames, durations, caption, key_color, content_fraction


def self_test(output_dir: Path) -> dict[str, Any]:
    output_dir.mkdir(parents=True, exist_ok=True)
    source = sticker_image.draw_test_mascot(720, variant=1)
    source_path = output_dir / "test-character.png"
    source.save(source_path, format="PNG", optimize=True)
    light_frames = light_motion_frames(
        source, motion="bounce", count=10, size=240, caption="加油", font_path=sticker_image.find_cjk_font()
    )
    light_path = output_dir / "light.gif"
    encode_gif(light_frames, [90] * len(light_frames), light_path, max_bytes=512000, overwrite=True)
    light_report = inspect_gif(
        light_path, expected_size=240, max_bytes=512000, preview_dir=output_dir / "light-preview"
    )

    key_source_frames: list[Image.Image] = []
    for index in range(6):
        frame = Image.new("RGBA", (720, 720), (0, 0, 0, 0))
        mascot = sticker_image.draw_test_mascot(560, variant=index)
        frame.alpha_composite(mascot, (70 + index * 8, 80 - index * 5))
        key_source_frames.append(frame)
    normalized, shared_report = normalize_shared(
        key_source_frames, size=240, caption="出发", font_path=sticker_image.find_cjk_font()
    )
    key_path = output_dir / "keyframes.gif"
    encode_gif(normalized, [110] * len(normalized), key_path, max_bytes=512000, overwrite=True)
    key_report = inspect_gif(
        key_path, expected_size=240, max_bytes=512000, preview_dir=output_dir / "keyframes-preview"
    )
    if not light_report["ok"] or not key_report["ok"]:
        raise AssertionError({"light": light_report, "keyframes": key_report})

    # Run the dynamic result through the same WeChat packaging path.
    dynamic_sources = output_dir / "dynamic-sources"
    dynamic_sources.mkdir(parents=True, exist_ok=True)
    entries: list[dict[str, Any]] = []
    captions = ["收到", "好的", "加油", "等等", "晚安", "谢谢", "走起", "笑死"]
    for index, caption in enumerate(captions, start=1):
        art = sticker_image.draw_test_mascot(720, variant=index)
        frames = light_motion_frames(
            art,
            motion=("bounce", "sway", "pulse")[index % 3],
            count=8,
            size=240,
            caption=caption,
            font_path=sticker_image.find_cjk_font(),
        )
        gif_path = dynamic_sources / f"{index:02d}.gif"
        encode_gif(frames, [100] * len(frames), gif_path, max_bytes=512000, overwrite=True)
        entries.append(
            {"id": f"{index:02d}", "caption": caption, "meaning": caption[:4], "action": "测试", "source": f"dynamic-sources/{gif_path.name}"}
        )
    character_path = output_dir / "dynamic-character.png"
    sticker_image.draw_test_mascot(720, variant=0).save(character_path, format="PNG", optimize=True)
    project = {
        "version": 1,
        "pack": {"name": "云猫动画", "mode": "dynamic", "intro": "用于验证动态微信表情完整工作流。", "copyright": "原创测试"},
        "character": {"references": ["dynamic-character.png"], "identity_notes": ["浅色主体、复杂轮廓"]},
        "stickers": entries,
        "assets": {"character_source": "dynamic-character.png", "background": "#7EA7B8"},
        "wechat": {"reward_enabled": False, "reward_line": ""},
        "ai_provenance": {"generated": False, "tool": "Pillow scripted test art", "date": "", "source_files_preserved": True},
    }
    project_path = output_dir / "dynamic-project.json"
    project_path.write_text(json.dumps(project, ensure_ascii=False, indent=2), encoding="utf-8")
    dynamic_package = wechat_package.build(
        project_path,
        output_dir / "dynamic-package",
        wechat_package.DEFAULT_SPEC,
        overwrite=True,
    )
    if not dynamic_package["ok"]:
        raise AssertionError(dynamic_package)
    return {
        "ok": True,
        "light_motion": light_report,
        "keyframes": key_report,
        "shared_coordinates": shared_report,
        "dynamic_package": {
            "ok": dynamic_package["ok"],
            "archive": dynamic_package["archive"],
            "warnings": dynamic_package["warnings"],
        },
        "output_dir": str(output_dir.resolve()),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    light = sub.add_parser("light", help="从一张透明图生成简单轻动效")
    light.add_argument("input", type=Path)
    light.add_argument("output", type=Path)
    light.add_argument("--motion", choices=("bounce", "sway", "pulse"), default="bounce")
    light.add_argument("--caption")
    light.add_argument("--font")
    light.add_argument("--frames", type=parse_positive, default=10)
    light.add_argument("--duration", type=parse_positive, default=90)
    light.add_argument("--size", type=parse_positive, default=240)
    light.add_argument("--max-bytes", type=parse_positive, default=512000)
    light.add_argument("--preview-dir", type=Path)
    light.add_argument("--overwrite", action="store_true")
    keys = sub.add_parser("keyframes", help="用连续关键帧manifest合成GIF")
    keys.add_argument("manifest", type=Path)
    keys.add_argument("output", type=Path)
    keys.add_argument("--font")
    keys.add_argument("--size", type=parse_positive, default=240)
    keys.add_argument("--max-bytes", type=parse_positive, default=512000)
    keys.add_argument("--preview-dir", type=Path)
    keys.add_argument("--overwrite", action="store_true")
    inspect = sub.add_parser("inspect", help="检查GIF循环、透明、帧数、尺寸和大小")
    inspect.add_argument("gif", type=Path)
    inspect.add_argument("--expected-size", type=parse_positive, default=240)
    inspect.add_argument("--max-bytes", type=parse_positive, default=512000)
    inspect.add_argument("--preview-dir", type=Path)
    test = sub.add_parser("self-test", help="运行轻动效与关键帧离线自检")
    test.add_argument("output_dir", type=Path)
    args = parser.parse_args()
    try:
        if args.command == "light":
            source = load_clean(args.input.resolve())
            font = sticker_image.find_cjk_font(args.font) if args.caption else None
            frames = light_motion_frames(
                source,
                motion=args.motion,
                count=args.frames,
                size=args.size,
                caption=args.caption,
                font_path=font,
            )
            encode = encode_gif(
                frames, [args.duration] * len(frames), args.output, max_bytes=args.max_bytes, overwrite=args.overwrite
            )
            if args.preview_dir:
                make_frame_preview(frames, args.preview_dir)
            report = {**encode, "inspection": inspect_gif(args.output, expected_size=args.size, max_bytes=args.max_bytes)}
        elif args.command == "keyframes":
            frames, durations, caption, _, content_fraction = load_keyframe_manifest(args.manifest.resolve())
            font = sticker_image.find_cjk_font(args.font) if caption else None
            normalized, shared = normalize_shared(
                frames,
                size=args.size,
                caption=caption,
                font_path=font,
                content_fraction=content_fraction,
            )
            encode = encode_gif(
                normalized, durations, args.output, max_bytes=args.max_bytes, overwrite=args.overwrite
            )
            if args.preview_dir:
                make_frame_preview(normalized, args.preview_dir)
            report = {
                **encode,
                "shared_coordinates": shared,
                "inspection": inspect_gif(args.output, expected_size=args.size, max_bytes=args.max_bytes),
            }
        elif args.command == "inspect":
            report = inspect_gif(
                args.gif.resolve(),
                expected_size=args.expected_size,
                max_bytes=args.max_bytes,
                preview_dir=args.preview_dir,
            )
        else:
            report = self_test(args.output_dir.resolve())
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if report.get("ok", report.get("inspection", {}).get("ok", True)) else 2
    except (FileNotFoundError, FileExistsError, ValueError, OSError, AssertionError) as exc:
        parser.exit(2, f"错误：{exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())
