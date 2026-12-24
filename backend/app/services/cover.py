from __future__ import annotations

import io
from pathlib import Path

from PIL import Image, ImageEnhance, ImageFilter, ImageOps

from app.models import CoverMode

MAX_ORIGINAL_SIDE = 1600
BLUR_RADIUS = 32
BLUR_BRIGHTNESS_FACTOR = 0.72
JPEG_QUALITY = 92


def _normalize_to_rgb(img: Image.Image) -> Image.Image:
    """Apply EXIF orientation and convert any transparency/palette mode cleanly to RGB."""
    transposed = ImageOps.exif_transpose(img)
    if transposed is not None:
        img = transposed

    if img.mode == "RGB":
        return img

    if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
        rgba = img.convert("RGBA")
        background = Image.new("RGB", rgba.size, (0, 0, 0))
        background.paste(rgba, mask=rgba.split()[3])
        return background

    return img.convert("RGB")


def process_cover(
    image_bytes: bytes,
    mode: CoverMode = "crop_square",
    target_size: int = 1000,
) -> tuple[bytes, str]:
    """
    Process cover artwork into RGB JPEG bytes according to the requested CoverMode:
      - "crop_square": 1:1 center crop by short side; downscale to target_size x target_size if larger.
      - "original": preserve original aspect ratio; downscale proportionally if longest side > 1600.
      - "blur_square": target_size x target_size canvas with blurred & slightly darkened cover-fill
        background, plus full aspect-preserved foreground centered on top.
    """
    if not image_bytes:
        raise ValueError("封面图片字节数据不能为空")
    if target_size <= 0:
        raise ValueError(f"target_size 必须为正整数，当前值: {target_size}")

    with Image.open(io.BytesIO(image_bytes)) as raw_img:
        img = _normalize_to_rgb(raw_img)

    width, height = img.size
    if width <= 0 or height <= 0:
        raise ValueError("无效的封面图片尺寸")

    if mode == "crop_square":
        short_side = min(width, height)
        left = (width - short_side) // 2
        top = (height - short_side) // 2
        result = img.crop((left, top, left + short_side, top + short_side))
        if short_side > target_size:
            result = result.resize((target_size, target_size), Image.Resampling.LANCZOS)

    elif mode == "original":
        longest_side = max(width, height)
        if longest_side > MAX_ORIGINAL_SIDE:
            scale = MAX_ORIGINAL_SIDE / longest_side
            new_w = max(1, round(width * scale))
            new_h = max(1, round(height * scale))
            result = img.resize((new_w, new_h), Image.Resampling.LANCZOS)
        else:
            result = img

    elif mode == "blur_square":
        # 底层：铺满 target_size x target_size，施加较强高斯模糊与轻微暗化以突出前景主体
        bg = ImageOps.fit(
            img,
            (target_size, target_size),
            method=Image.Resampling.LANCZOS,
            centering=(0.5, 0.5),
        )
        bg = bg.filter(ImageFilter.GaussianBlur(radius=BLUR_RADIUS))
        bg = ImageEnhance.Brightness(bg).enhance(BLUR_BRIGHTNESS_FACTOR)

        # 上层：完整原图等比缩放后居中贴合
        scale = target_size / max(width, height)
        fg_w = max(1, round(width * scale))
        fg_h = max(1, round(height * scale))
        fg = img.resize((fg_w, fg_h), Image.Resampling.LANCZOS)

        offset_x = (target_size - fg_w) // 2
        offset_y = (target_size - fg_h) // 2
        bg.paste(fg, (offset_x, offset_y))
        result = bg

    else:
        raise ValueError(f"不支持的封面处理模式: {mode}")

    out_buf = io.BytesIO()
    result.save(out_buf, format="JPEG", quality=JPEG_QUALITY, optimize=True)
    return out_buf.getvalue(), "image/jpeg"


def process_cover_file(
    cover_path: str | Path,
    mode: CoverMode = "crop_square",
    target_size: int = 1000,
) -> tuple[bytes, str]:
    """Read cover image file from disk and process it via process_cover."""
    path = Path(cover_path)
    if not path.is_file():
        raise FileNotFoundError(f"封面文件不存在: {path}")
    return process_cover(path.read_bytes(), mode=mode, target_size=target_size)
