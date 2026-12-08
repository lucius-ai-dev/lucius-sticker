#!/usr/bin/env python3
"""Deterministic static-sticker processing for lucius-sticker.

This file includes MIT-licensed adaptations from MemeSticker's
scripts/sticker_sheet_lib.py. See ../THIRD_PARTY_NOTICES.md.
"""

from __future__ import annotations

import argparse
import json
import math
import tempfile
from collections import deque
from dataclasses import asdict, dataclass
from pathlib import Path
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont


@dataclass
class BoundaryDiagnostic:
    axis: str
    index: int
    ideal: float
    chosen: int
    density: float
    search_start: int
    search_end: int


def parse_color(value: str | None) -> tuple[int, int, int] | None:
    if value is None:
        return None
    text = value.strip().lstrip("#")
    if len(text) != 6:
        raise ValueError(f"颜色必须为 #RRGGBB：{value}")
    try:
        return tuple(int(text[i : i + 2], 16) for i in (0, 2, 4))
    except ValueError as exc:
        raise ValueError(f"无效颜色：{value}") from exc


def estimate_background(arr: np.ndarray, band_fraction: float = 0.05) -> np.ndarray:
    height, width, _ = arr.shape
    band = max(1, min(24, round(min(height, width) * band_fraction)))
    samples = np.concatenate(
        [
            arr[:band, :, :3].reshape(-1, 3),
            arr[-band:, :, :3].reshape(-1, 3),
            arr[:, :band, :3].reshape(-1, 3),
            arr[:, -band:, :3].reshape(-1, 3),
        ],
        axis=0,
    )
    return np.median(samples.astype(np.float32), axis=0)


def foreground_mask(
    arr: np.ndarray, threshold: float, key_color: tuple[int, int, int] | None = None
) -> tuple[np.ndarray, np.ndarray]:
    rgb = arr[:, :, :3].astype(np.float32)
    alpha = arr[:, :, 3]
    edge_alpha = np.concatenate([alpha[0], alpha[-1], alpha[:, 0], alpha[:, -1]])
    if float(np.mean(edge_alpha < 32)) > 0.20:
        return alpha > 24, np.array([0, 0, 0], dtype=np.float32)
    background = (
        np.array(key_color, dtype=np.float32)
        if key_color is not None
        else estimate_background(arr)
    )
    distance = np.linalg.norm(rgb - background[None, None, :], axis=2)
    return distance > threshold, background


def smooth_1d(values: np.ndarray, radius: int) -> np.ndarray:
    if radius <= 0:
        return values.astype(np.float64)
    kernel = np.ones(radius * 2 + 1, dtype=np.float64) / (radius * 2 + 1)
    return np.convolve(values.astype(np.float64), kernel, mode="same")


def pick_boundary(
    density: np.ndarray,
    ideal: float,
    cell_span: float,
    search_fraction: float,
    axis: str,
    index: int,
) -> BoundaryDiagnostic:
    radius = max(4, round(cell_span * search_fraction))
    start = max(1, round(ideal) - radius)
    end = min(len(density) - 2, round(ideal) + radius)
    smoothed = smooth_1d(density, max(1, round(cell_span * 0.012)))
    candidates = np.arange(start, end + 1)
    location_penalty = np.abs(candidates - ideal) / max(1.0, radius)
    scores = smoothed[candidates] + 0.012 * location_penalty
    chosen = int(candidates[int(np.argmin(scores))])
    return BoundaryDiagnostic(
        axis, index, float(ideal), chosen, float(smoothed[chosen]), start, end
    )


def find_boundaries(
    mask: np.ndarray, rows: int, cols: int, search_fraction: float
) -> tuple[list[BoundaryDiagnostic], list[BoundaryDiagnostic]]:
    height, width = mask.shape
    x_density = mask.mean(axis=0)
    y_density = mask.mean(axis=1)
    x_diags = [
        pick_boundary(x_density, width * i / cols, width / cols, search_fraction, "x", i)
        for i in range(1, cols)
    ]
    y_diags = [
        pick_boundary(y_density, height * i / rows, height / rows, search_fraction, "y", i)
        for i in range(1, rows)
    ]
    return x_diags, y_diags


def bbox_from_mask(mask: np.ndarray) -> tuple[int, int, int, int] | None:
    ys, xs = np.where(mask)
    if len(xs) == 0:
        return None
    return int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1


def edge_contact_fraction(mask: np.ndarray, fraction: float = 0.035) -> float:
    height, width = mask.shape
    gx = max(1, round(width * fraction))
    gy = max(1, round(height * fraction))
    strips = np.concatenate(
        [mask[:gy].ravel(), mask[-gy:].ravel(), mask[:, :gx].ravel(), mask[:, -gx:].ravel()]
    )
    return float(strips.mean()) if strips.size else 0.0


def connected_edge_background(
    rgb: np.ndarray, background: np.ndarray, tolerance: float
) -> np.ndarray:
    height, width = rgb.shape[:2]
    distance = np.linalg.norm(rgb.astype(np.float32) - background[None, None, :], axis=2)
    eligible = distance <= tolerance
    seen = np.zeros((height, width), dtype=np.uint8)
    queue: deque[tuple[int, int]] = deque()
    for x in range(width):
        for y in (0, height - 1):
            if eligible[y, x] and not seen[y, x]:
                seen[y, x] = 1
                queue.append((y, x))
    for y in range(height):
        for x in (0, width - 1):
            if eligible[y, x] and not seen[y, x]:
                seen[y, x] = 1
                queue.append((y, x))
    while queue:
        y, x = queue.popleft()
        for ny, nx in ((y - 1, x), (y + 1, x), (y, x - 1), (y, x + 1)):
            if 0 <= ny < height and 0 <= nx < width and eligible[ny, nx] and not seen[ny, nx]:
                seen[ny, nx] = 1
                queue.append((ny, nx))
    return seen.astype(bool)


def cleanup_alpha(alpha: np.ndarray) -> np.ndarray:
    image = Image.fromarray(alpha.astype(np.uint8))
    image = image.filter(ImageFilter.MedianFilter(3)).filter(ImageFilter.GaussianBlur(0.35))
    result = np.array(image)
    result[result < 4] = 0
    result[result > 251] = 255
    return result


def unmix_key_color(rgb: np.ndarray, background: np.ndarray, alpha01: np.ndarray) -> np.ndarray:
    alpha_safe = np.maximum(alpha01[:, :, None], 1.0 / 255.0)
    foreground = (rgb.astype(np.float32) - (1.0 - alpha_safe) * background) / alpha_safe
    foreground[alpha01 <= 0.02] = 0
    return np.clip(np.round(foreground), 0, 255).astype(np.uint8)


def extract_alpha(
    image: Image.Image,
    key_color: tuple[int, int, int] | None = None,
    tolerance: float = 46.0,
) -> tuple[Image.Image, dict]:
    arr = np.array(image.convert("RGBA"))
    rgb = arr[:, :, :3]
    original_alpha = arr[:, :, 3]
    edge_alpha = np.concatenate(
        [original_alpha[0], original_alpha[-1], original_alpha[:, 0], original_alpha[:, -1]]
    )
    if float(np.mean(edge_alpha < 32)) > 0.20:
        out = arr.copy()
        out[:, :, 3] = cleanup_alpha(original_alpha)
        return Image.fromarray(out), {"method": "existing-alpha", "warnings": []}

    background = (
        np.array(key_color, dtype=np.float32)
        if key_color is not None
        else estimate_background(arr, 0.06)
    )
    luminance = float(np.mean(background))
    chroma = float(np.max(background) - np.min(background))
    warnings: list[str] = []
    if luminance > 235 and chroma < 18:
        warnings.append(
            "背景接近白色，白色羊毛、描边或高光可能与背景混淆；必须人工检查边缘。"
        )

    distance = np.linalg.norm(rgb.astype(np.float32) - background[None, None, :], axis=2)
    low = 8.0
    high = max(58.0, tolerance * 1.65)
    alpha01 = np.clip((distance - low) / max(1.0, high - low), 0.0, 1.0)
    edge_background = connected_edge_background(rgb, background, max(tolerance, 48.0))
    alpha01[edge_background] = 0.0
    alpha_u8 = cleanup_alpha(np.round(alpha01 * 255).astype(np.uint8))
    alpha_clean = alpha_u8.astype(np.float32) / 255.0
    clean_rgb = unmix_key_color(rgb, background, alpha_clean)
    out = arr.copy()
    out[:, :, :3] = clean_rgb
    out[:, :, 3] = np.minimum(alpha_u8, original_alpha)
    return Image.fromarray(out), {
        "method": "soft-key-matte+despill",
        "background_rgb": [round(float(v), 2) for v in background],
        "warnings": warnings,
    }


def fit_static(
    image: Image.Image,
    canvas_size: int,
    content_fraction: float,
    caption_height: int = 0,
) -> tuple[Image.Image, tuple[int, int, int, int] | None]:
    rgba = image.convert("RGBA")
    bbox = rgba.getchannel("A").point(lambda value: 255 if value > 16 else 0).getbbox()
    canvas = Image.new("RGBA", (canvas_size, canvas_size), (0, 0, 0, 0))
    if bbox is None:
        return canvas, None
    crop = rgba.crop(bbox)
    available_height = max(1, canvas_size - caption_height)
    target_width = max(1, round(canvas_size * content_fraction))
    target_height = max(1, round(available_height * content_fraction))
    scale = min(target_width / crop.width, target_height / crop.height)
    width = max(1, round(crop.width * scale))
    height = max(1, round(crop.height * scale))
    crop = crop.resize((width, height), Image.Resampling.LANCZOS)
    x = (canvas_size - width) // 2
    y = max(0, (available_height - height) // 2)
    canvas.alpha_composite(crop, (x, y))
    return canvas, (x, y, x + width, y + height)


def find_cjk_font(explicit: str | None = None) -> Path:
    candidates = [
        explicit,
        "/System/Library/Fonts/PingFang.ttc",
        "/System/Library/Fonts/STHeiti Medium.ttc",
        "C:/Windows/Fonts/msyh.ttc",
        "C:/Windows/Fonts/simhei.ttf",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    ]
    for candidate in candidates:
        if candidate and Path(candidate).exists():
            return Path(candidate)
    raise FileNotFoundError("未找到中文字体；请使用 --font 指定有授权的中文TTF/TTC字体。")


def text_width(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont) -> int:
    box = draw.textbbox((0, 0), text, font=font, stroke_width=0)
    return box[2] - box[0]


def choose_caption_layout(
    text: str, font_path: Path, max_width: int, max_height: int, max_lines: int = 2
) -> tuple[list[str], ImageFont.FreeTypeFont, int]:
    if not text.strip():
        raise ValueError("caption 不能为空")
    probe = ImageDraw.Draw(Image.new("L", (max_width, max_height)))
    candidates: list[list[str]] = [[text]]
    if len(text) > 1 and max_lines >= 2:
        center = len(text) / 2
        for split in sorted(range(1, len(text)), key=lambda i: abs(i - center)):
            candidates.append([text[:split], text[split:]])
    for size in range(max(18, max_height // 2), 15, -1):
        font = ImageFont.truetype(str(font_path), size=size)
        line_height = size + max(2, round(size * 0.12))
        for lines in candidates:
            if len(lines) * line_height <= max_height and all(
                text_width(probe, line, font) <= max_width for line in lines
            ):
                return lines, font, line_height
    raise ValueError(f"文案无法放入画布：{text!r}")


def add_caption(
    canvas: Image.Image,
    caption: str,
    font_path: Path,
    caption_height: int,
    fill: tuple[int, int, int],
    stroke_fill: tuple[int, int, int],
) -> None:
    draw = ImageDraw.Draw(canvas)
    lines, font, line_height = choose_caption_layout(
        caption, font_path, round(canvas.width * 0.90), caption_height - 4
    )
    top = canvas.height - caption_height + max(0, (caption_height - line_height * len(lines)) // 2)
    for index, line in enumerate(lines):
        draw.text(
            (canvas.width // 2, top + index * line_height),
            line,
            font=font,
            anchor="ma",
            fill=fill + (255,),
            stroke_width=max(1, round(font.size * 0.08)),
            stroke_fill=stroke_fill + (255,),
        )


def prepare_static(
    image: Image.Image,
    *,
    canvas_size: int = 240,
    content_fraction: float = 0.82,
    key_color: tuple[int, int, int] | None = None,
    caption: str | None = None,
    font_path: Path | None = None,
    text_color: tuple[int, int, int] = (58, 36, 27),
    stroke_color: tuple[int, int, int] = (255, 255, 255),
) -> tuple[Image.Image, dict]:
    cleaned, alpha_report = extract_alpha(image, key_color)
    caption_height = round(canvas_size * 0.27) if caption else 0
    canvas, bbox = fit_static(cleaned, canvas_size, content_fraction, caption_height)
    if caption:
        font = font_path or find_cjk_font()
        add_caption(canvas, caption, font, caption_height, text_color, stroke_color)
    report = {
        "canvas_size": [canvas_size, canvas_size],
        "content_bbox": list(bbox) if bbox else None,
        "caption": caption or "",
        "alpha": alpha_report,
    }
    return canvas, report


def save_png(image: Image.Image, path: Path, overwrite: bool) -> None:
    if path.exists() and not overwrite:
        raise FileExistsError(f"文件已存在；如需替换请加 --overwrite：{path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(path, format="PNG", optimize=True)


def load_captions(path: Path | None, expected: int) -> list[str | None]:
    if path is None:
        return [None] * expected
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, list) or len(data) != expected or not all(
        isinstance(item, str) for item in data
    ):
        raise ValueError(f"文案JSON必须是包含{expected}个字符串的数组。")
    return data


def make_preview(paths: list[Path], output: Path, columns: int = 4, tile: int = 240) -> None:
    if not paths:
        return
    rows = math.ceil(len(paths) / columns)
    preview = Image.new("RGB", (columns * tile, rows * tile), "#E9EDF1")
    for index, path in enumerate(paths):
        sticker = Image.open(path).convert("RGBA").resize((tile, tile), Image.Resampling.LANCZOS)
        cell = Image.new("RGB", (tile, tile), "#F6F7F8" if index % 2 == 0 else "#D9DDE2")
        cell.paste(sticker, (0, 0), sticker)
        preview.paste(cell, ((index % columns) * tile, (index // columns) * tile))
    output.parent.mkdir(parents=True, exist_ok=True)
    preview.save(output, format="PNG", optimize=True)


def split_sheet(
    input_path: Path,
    output_dir: Path,
    *,
    rows: int,
    cols: int,
    canvas_size: int,
    content_fraction: float,
    key_color: tuple[int, int, int] | None,
    captions: list[str | None],
    font_path: Path | None,
    overwrite: bool,
    force: bool,
) -> dict:
    image = Image.open(input_path).convert("RGBA")
    arr = np.array(image)
    mask, background = foreground_mask(arr, 30.0, key_color)
    height, width = mask.shape
    if width < cols * 80 or height < rows * 80:
        raise ValueError(f"宫格图尺寸过小：{width}×{height}")
    x_diags, y_diags = find_boundaries(mask, rows, cols, 0.24)
    problems = [
        f"{item.axis}方向第{item.index}条沟槽内容过密：{item.density:.4f}"
        for item in [*x_diags, *y_diags]
        if item.density > 0.075
    ]
    xs = [0] + [item.chosen for item in x_diags] + [width]
    ys = [0] + [item.chosen for item in y_diags] + [height]
    cells: list[tuple[int, Image.Image, float]] = []
    index = 0
    for row in range(rows):
        for col in range(cols):
            index += 1
            left, top, right, bottom = xs[col], ys[row], xs[col + 1], ys[row + 1]
            cell_mask = mask[top:bottom, left:right]
            edge = edge_contact_fraction(cell_mask)
            if bbox_from_mask(cell_mask) is None:
                problems.append(f"第{index:02d}格为空")
            if edge > 0.22:
                problems.append(f"第{index:02d}格内容接近或穿过边缘：{edge:.4f}")
            cells.append((index, image.crop((left, top, right, bottom)), edge))
    if problems and not force:
        output_dir.mkdir(parents=True, exist_ok=True)
        report = {
            "ok": False,
            "reason": "unsafe_sheet_layout",
            "problems": problems,
            "cuts": {"x": xs, "y": ys},
            "boundary_diagnostics": [asdict(item) for item in [*x_diags, *y_diags]],
        }
        (output_dir / "report.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        return report

    stickers_dir = output_dir / "stickers"
    outputs: list[Path] = []
    item_reports: list[dict] = []
    for cell_index, cell, edge in cells:
        caption = captions[cell_index - 1]
        sticker, item_report = prepare_static(
            cell,
            canvas_size=canvas_size,
            content_fraction=content_fraction,
            key_color=key_color or tuple(round(float(v)) for v in background),
            caption=caption,
            font_path=font_path,
        )
        destination = stickers_dir / f"{cell_index:02d}.png"
        save_png(sticker, destination, overwrite)
        outputs.append(destination)
        item_report.update({"index": cell_index, "file": str(destination), "edge_contact": edge})
        item_reports.append(item_report)
    make_preview(outputs, output_dir / "preview.png", min(4, cols))
    report = {
        "ok": True,
        "input": str(input_path.resolve()),
        "sheet_size": [width, height],
        "grid": [cols, rows],
        "count": len(outputs),
        "cuts": {"x": xs, "y": ys},
        "background_rgb": [round(float(v), 2) for v in background],
        "items": item_reports,
        "warnings": problems,
    }
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return report


def inspect_paths(target: Path, expected_size: int, max_bytes: int) -> dict:
    paths = [target] if target.is_file() else sorted(target.glob("*.png"))
    failures: list[str] = []
    warnings: list[str] = []
    rows: list[dict] = []
    if not paths:
        failures.append(f"没有找到PNG：{target}")
    for path in paths:
        try:
            image = Image.open(path).convert("RGBA")
        except Exception as exc:  # Pillow supplies format-specific details.
            failures.append(f"{path.name} 无法读取：{exc}")
            continue
        alpha = image.getchannel("A")
        extrema = alpha.getextrema()
        bbox = alpha.point(lambda value: 255 if value > 16 else 0).getbbox()
        edge = np.array(alpha) > 16
        edge_fraction = edge_contact_fraction(edge)
        size_bytes = path.stat().st_size
        if image.size != (expected_size, expected_size):
            failures.append(f"{path.name} 尺寸为{image.size}，应为{expected_size}×{expected_size}")
        if extrema[0] > 0:
            failures.append(f"{path.name} 没有透明像素")
        if bbox is None:
            failures.append(f"{path.name} 为空图")
        if size_bytes > max_bytes:
            failures.append(f"{path.name} 超过{max_bytes}字节")
        if edge_fraction > 0.02:
            warnings.append(f"{path.name} 内容接近画布边缘：{edge_fraction:.4f}")
        rows.append(
            {
                "file": str(path),
                "size": list(image.size),
                "bytes": size_bytes,
                "alpha_extrema": list(extrema),
                "content_bbox": list(bbox) if bbox else None,
                "edge_contact": edge_fraction,
            }
        )
    return {"ok": not failures, "files": rows, "failures": failures, "warnings": warnings}


def draw_test_mascot(
    size: int = 720,
    *,
    variant: int = 0,
    background: tuple[int, int, int] | None = None,
) -> Image.Image:
    """Draw original light-colored cartoon test art with real outline complexity."""
    scale = 3
    side = size * scale
    image = Image.new(
        "RGBA",
        (side, side),
        (*background, 255) if background else (0, 0, 0, 0),
    )
    draw = ImageDraw.Draw(image)

    def sbox(values: tuple[float, float, float, float]) -> tuple[int, int, int, int]:
        return tuple(round(value * side) for value in values)

    outline = "#46342D"
    fur = "#FFF5DE"
    inner = "#F4B6B1"
    scarf = ["#67A7C7", "#E19470", "#7DB48A"][variant % 3]
    width = max(5, round(side * 0.018))
    shift = ((variant % 3) - 1) * 0.025

    # Tail, ears, head and body use overlapping curves to exercise complex edges.
    draw.ellipse(sbox((0.68 + shift, 0.56, 0.90 + shift, 0.77)), fill=fur, outline=outline, width=width)
    draw.ellipse(sbox((0.20 + shift, 0.22, 0.39 + shift, 0.46)), fill=fur, outline=outline, width=width)
    draw.ellipse(sbox((0.61 + shift, 0.22, 0.80 + shift, 0.46)), fill=fur, outline=outline, width=width)
    draw.ellipse(sbox((0.24 + shift, 0.13, 0.76 + shift, 0.62)), fill=fur, outline=outline, width=width)
    draw.rounded_rectangle(
        sbox((0.30 + shift, 0.49, 0.70 + shift, 0.84)),
        radius=round(side * 0.12),
        fill=fur,
        outline=outline,
        width=width,
    )
    draw.ellipse(sbox((0.27 + shift, 0.72, 0.45 + shift, 0.91)), fill=fur, outline=outline, width=width)
    draw.ellipse(sbox((0.55 + shift, 0.72, 0.73 + shift, 0.91)), fill=fur, outline=outline, width=width)

    # Face and small details remain visible after reduction to chat size.
    eye_y = 0.34 + (0.01 if variant % 2 else 0)
    if variant % 4 == 2:
        draw.arc(sbox((0.34 + shift, eye_y, 0.44 + shift, eye_y + 0.07)), 195, 345, fill=outline, width=width)
        draw.arc(sbox((0.56 + shift, eye_y, 0.66 + shift, eye_y + 0.07)), 195, 345, fill=outline, width=width)
    else:
        draw.ellipse(sbox((0.37 + shift, eye_y, 0.42 + shift, eye_y + 0.075)), fill=outline)
        draw.ellipse(sbox((0.58 + shift, eye_y, 0.63 + shift, eye_y + 0.075)), fill=outline)
    draw.ellipse(sbox((0.31 + shift, 0.42, 0.42 + shift, 0.50)), fill="#F6C3BB")
    draw.ellipse(sbox((0.58 + shift, 0.42, 0.69 + shift, 0.50)), fill="#F6C3BB")
    draw.arc(sbox((0.43 + shift, 0.39, 0.57 + shift, 0.51)), 10, 170, fill=outline, width=width)

    draw.polygon(
        [
            (round((0.31 + shift) * side), round(0.52 * side)),
            (round((0.69 + shift) * side), round(0.52 * side)),
            (round((0.62 + shift) * side), round(0.67 * side)),
            (round((0.38 + shift) * side), round(0.67 * side)),
        ],
        fill=scarf,
        outline=outline,
    )
    draw.ellipse(sbox((0.45 + shift, 0.54, 0.55 + shift, 0.64)), fill="#FFD778", outline=outline, width=width)

    # Whiskers and motion marks intentionally create thin, difficult edges.
    direction = -1 if variant % 2 else 1
    for offset in (-0.025, 0.02):
        y = (0.40 + offset) * side
        x0 = (0.25 + shift) * side
        x1 = (0.12 + shift + direction * 0.012) * side
        draw.line((x0, y, x1, y + direction * offset * side), fill=outline, width=max(3, width // 2))
    if variant % 3 == 1:
        draw.arc(sbox((0.72, 0.08, 0.88, 0.25)), 190, 305, fill="#E19470", width=width)
    elif variant % 3 == 2:
        draw.line(sbox((0.75, 0.13, 0.88, 0.05)), fill="#67A7C7", width=width)

    return image.resize((size, size), Image.Resampling.LANCZOS)


def make_test_cartoon_sheet(path: Path, rows: int = 2, cols: int = 3) -> None:
    key = (0, 229, 255)
    cell = 360
    sheet = Image.new("RGB", (cols * cell, rows * cell), key)
    for index in range(rows * cols):
        mascot = draw_test_mascot(320, variant=index, background=key).convert("RGB")
        sheet.paste(mascot, ((index % cols) * cell + 20, (index // cols) * cell + 20))
    path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(path, format="PNG", optimize=True)


def run_self_test(output_dir: Path | None = None) -> dict:
    temp_context = tempfile.TemporaryDirectory(prefix="lucius-sticker-test-") if output_dir is None else None
    root = Path(temp_context.name) if temp_context else output_dir
    assert root is not None
    root.mkdir(parents=True, exist_ok=True)
    try:
        key = (0, 229, 255)
        sheet_path = root / "sheet.png"
        make_test_cartoon_sheet(sheet_path)
        captions = ["收到", "好的", "加油", "等等", "晚安", "谢谢"]
        report = split_sheet(
            sheet_path,
            root / "build",
            rows=2,
            cols=3,
            canvas_size=240,
            content_fraction=0.72,
            key_color=key,
            captions=captions,
            font_path=find_cjk_font(),
            overwrite=True,
            force=False,
        )
        if not report.get("ok"):
            raise AssertionError(report)
        audit = inspect_paths(root / "build" / "stickers", 240, 512000)
        if not audit["ok"] or len(audit["files"]) != 6:
            raise AssertionError(audit)
        light_pixel_counts: list[int] = []
        for item in audit["files"]:
            rgba = np.array(Image.open(item["file"]).convert("RGBA"))
            light = (rgba[:, :, :3].mean(axis=2) > 220) & (rgba[:, :, 3] > 200)
            light_pixel_counts.append(int(light.sum()))
        if min(light_pixel_counts) < 500:
            raise AssertionError(f"浅色主体疑似被误抠：{light_pixel_counts}")
        chat_paths = [Path(item["file"]) for item in audit["files"]]
        make_preview(chat_paths, root / "chat-preview.png", columns=3, tile=96)
        return {
            "ok": True,
            "generated": 6,
            "test_art": "project-owned scripted cartoon",
            "light_pixel_counts": light_pixel_counts,
            "audit": audit,
            "output_dir": str(root.resolve()),
        }
    finally:
        if temp_context:
            temp_context.cleanup()


def add_common_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--canvas-size", type=int, default=240)
    parser.add_argument("--content-fraction", type=float, default=0.78)
    parser.add_argument("--key-color", help="纯色背景，例如 #00E5FF")
    parser.add_argument("--font", help="中文TTF/TTC字体路径")
    parser.add_argument("--overwrite", action="store_true", help="只覆盖本命令的目标文件")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    prepare = sub.add_parser("prepare", help="处理一张静态表情")
    prepare.add_argument("input", type=Path)
    prepare.add_argument("output", type=Path)
    prepare.add_argument("--caption")
    add_common_options(prepare)

    split = sub.add_parser("split-sheet", help="安全切割宫格图并处理为独立PNG")
    split.add_argument("input", type=Path)
    split.add_argument("output_dir", type=Path)
    split.add_argument("--rows", type=int, required=True)
    split.add_argument("--cols", type=int, required=True)
    split.add_argument("--captions-json", type=Path)
    split.add_argument("--force", action="store_true", help="仅在人工确认切割线后绕过安全拦截")
    add_common_options(split)

    inspect = sub.add_parser("inspect", help="检查静态PNG尺寸、透明度和边缘")
    inspect.add_argument("target", type=Path)
    inspect.add_argument("--expected-size", type=int, default=240)
    inspect.add_argument("--max-bytes", type=int, default=512000)
    self_test = sub.add_parser("self-test", help="运行无需私有素材的离线自检")
    self_test.add_argument("--output-dir", type=Path, help="保留自检素材与预览")

    args = parser.parse_args()
    try:
        if args.command == "prepare":
            font = find_cjk_font(args.font) if args.caption else None
            image, report = prepare_static(
                Image.open(args.input),
                canvas_size=args.canvas_size,
                content_fraction=args.content_fraction,
                key_color=parse_color(args.key_color),
                caption=args.caption,
                font_path=font,
            )
            save_png(image, args.output, args.overwrite)
            report["file"] = str(args.output.resolve())
            print(json.dumps(report, ensure_ascii=False, indent=2))
            return 0
        if args.command == "split-sheet":
            if args.rows < 1 or args.cols < 1:
                raise ValueError("rows和cols必须大于0")
            captions = load_captions(args.captions_json, args.rows * args.cols)
            font = find_cjk_font(args.font) if any(captions) else None
            report = split_sheet(
                args.input,
                args.output_dir,
                rows=args.rows,
                cols=args.cols,
                canvas_size=args.canvas_size,
                content_fraction=args.content_fraction,
                key_color=parse_color(args.key_color),
                captions=captions,
                font_path=font,
                overwrite=args.overwrite,
                force=args.force,
            )
            print(json.dumps(report, ensure_ascii=False, indent=2))
            return 0 if report.get("ok") else 3
        if args.command == "inspect":
            report = inspect_paths(args.target, args.expected_size, args.max_bytes)
            print(json.dumps(report, ensure_ascii=False, indent=2))
            return 0 if report["ok"] else 2
        report = run_self_test(args.output_dir)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0
    except (FileNotFoundError, FileExistsError, ValueError, OSError) as exc:
        parser.exit(2, f"错误：{exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())
