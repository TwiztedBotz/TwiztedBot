"""Generate bundled PNG and ICO assets from the Twizted Bot key art."""

from __future__ import annotations

import os
import struct
import sys
from typing import Iterable, List, Tuple

import cv2
import numpy as np

DEFAULT_SRC = (
    r"<local-path>"
    r"7cf0a960341b\.user_uploaded\media_1795265850989_2e3ae35a.jpg"
)
ASSETS_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "assets"
)

# #080A0F in BGR
BG_BGR = np.array([15.0, 10.0, 8.0], dtype=np.float32)


def _feather_to_bg(img: np.ndarray, pad: int, bg: np.ndarray = BG_BGR) -> np.ndarray:
    """Smoothly blend the outer `pad` pixels of `img` toward `bg`."""
    h, w = img.shape[:2]
    ys = np.arange(h, dtype=np.float32)[:, None]
    xs = np.arange(w, dtype=np.float32)[None, :]
    dy = np.minimum(ys, (h - 1) - ys)
    dx = np.minimum(xs, (w - 1) - xs)
    dist = np.minimum(dx, dy)
    alpha = np.clip(dist / max(float(pad), 1.0), 0.0, 1.0)
    alpha = alpha * alpha * (3.0 - 2.0 * alpha)
    alpha3 = alpha[:, :, None]
    out = img.astype(np.float32) * alpha3 + bg[None, None, :] * (1.0 - alpha3)
    return np.clip(out, 0, 255).astype(np.uint8)


def _build_emblem(src: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    # Stop at y=364 right above the "BOT" serif T so no corner text bleeds in
    crop = src[16:364, 338:686].copy()  # 348x348 centered on x=512
    blended = _feather_to_bg(crop, pad=14)
    img_52 = cv2.resize(blended, (52, 52), interpolation=cv2.INTER_AREA)
    img_128 = cv2.resize(blended, (128, 128), interpolation=cv2.INTER_AREA)
    return img_52, img_128


def _build_wordmark(src: np.ndarray) -> np.ndarray:
    # Crop beveled molten-steel "TWIZTED BOT" lettering
    crop = src[362:478, 186:838].astype(np.float32)  # 116x652
    h, w = crop.shape[:2]

    # Suppress skull chin ring & vertical glow traces above inner letters "ZTE D"
    # Tall flanking letters T/B occupy x<70 (left T), x=405..485 (B), x>585 (right T).
    suppress = np.ones((h, w), dtype=np.float32)
    ys = np.arange(h, dtype=np.float32)[:, None]
    xs = np.arange(w, dtype=np.float32)[None, :]
    # Fade rows 0..14 cleanly only between x=190..402 (above ZTED) and 490..585
    in_mid = ((xs >= 190.0) & (xs <= 402.0)) | ((xs >= 490.0) & (xs <= 585.0))
    row_fade = np.clip((ys - 12.0) / 5.0, 0.0, 1.0)
    suppress = np.where(in_mid, row_fade, suppress)
    suppress = cv2.GaussianBlur(suppress, (5, 5), 1.0)

    b, g, r = crop[:, :, 0], crop[:, :, 1], crop[:, :, 2]
    mx = np.maximum(r, np.maximum(g, b))
    mn = np.minimum(r, np.minimum(g, b))
    sat = (mx - mn) / np.maximum(mx, 1.0)

    # Map low-brightness, low-saturation Gothic stone pixels smoothly into #080A0F
    luma_factor = np.clip((mx - 42.0) / 58.0, 0.0, 1.0)
    sat_factor = np.clip((sat - 0.14) / 0.25, 0.0, 1.0) * np.clip((mx - 22.0) / 30.0, 0.0, 1.0)
    mask = np.maximum(luma_factor, sat_factor) * suppress
    mask = cv2.GaussianBlur(mask.astype(np.float32), (3, 3), 0.6)
    mask = np.clip(mask * 1.15, 0.0, 1.0)

    mixed = crop * mask[:, :, None] + BG_BGR[None, None, :] * (1.0 - mask[:, :, None])
    feathered = _feather_to_bg(np.clip(mixed, 0, 255).astype(np.uint8), pad=6)
    return cv2.resize(feathered, (186, 33), interpolation=cv2.INTER_AREA)


def _build_banner(src: np.ndarray) -> np.ndarray:
    banner = cv2.resize(src, (240, 134), interpolation=cv2.INTER_AREA)
    # 1px #6E2E17 (BGR: 23, 46, 110) ember border
    cv2.rectangle(banner, (0, 0), (239, 133), (23, 46, 110), 1)
    # 6px #F0A43A (BGR: 58, 164, 240) tactical corner ticks
    tick_col = (58, 164, 240)
    t = 6
    cv2.line(banner, (0, 0), (t, 0), tick_col, 1)
    cv2.line(banner, (0, 0), (0, t), tick_col, 1)
    cv2.line(banner, (239 - t, 0), (239, 0), tick_col, 1)
    cv2.line(banner, (239, 0), (239, t), tick_col, 1)
    cv2.line(banner, (0, 133), (t, 133), tick_col, 1)
    cv2.line(banner, (0, 133 - t), (0, 133), tick_col, 1)
    cv2.line(banner, (239 - t, 133), (239, 133), tick_col, 1)
    cv2.line(banner, (239, 133 - t), (239, 133), tick_col, 1)
    return banner


def _rounded_square_alpha(size: int, radius_frac: float = 0.18) -> np.ndarray:
    """Create a smooth rounded-square alpha mask [0..255] of shape (size, size)."""
    scale = 4
    hi = size * scale
    r = max(2, int(round(hi * radius_frac)))
    mask = np.zeros((hi, hi), dtype=np.uint8)
    cv2.rectangle(mask, (r, 0), (hi - r - 1, hi - 1), 255, -1)
    cv2.rectangle(mask, (0, r), (hi - 1, hi - r - 1), 255, -1)
    for cx, cy in ((r, r), (hi - r - 1, r), (r, hi - r - 1), (hi - r - 1, hi - r - 1)):
        cv2.circle(mask, (cx, cy), r, 255, -1)
    if scale > 1:
        mask = cv2.resize(mask, (size, size), interpolation=cv2.INTER_AREA)
    return mask


def _pack_ico(crop_bgr: np.ndarray, out_path: str, sizes: Iterable[int] = (16, 32, 48, 64, 256)) -> None:
    """Pack a valid Windows multi-size .ico (32-bit BGRA DIB <= 64px, PNG for 256px)."""
    entries: List[Tuple[int, bytes]] = []
    for s in sizes:
        interp = cv2.INTER_AREA if s < crop_bgr.shape[0] else cv2.INTER_CUBIC
        resized = cv2.resize(crop_bgr, (s, s), interpolation=interp)
        alpha = _rounded_square_alpha(s, 0.18)
        bgra = cv2.merge([resized[:, :, 0], resized[:, :, 1], resized[:, :, 2], alpha])

        if s >= 256:
            ok, buf = cv2.imencode(".png", bgra)
            if not ok:
                raise RuntimeError(f"Failed to encode {s}x{s} PNG for ICO")
            entries.append((s, buf.tobytes()))
        else:
            header = struct.pack(
                "<IIIHHIIIIII",
                40,          # biSize
                s,           # biWidth
                s * 2,       # biHeight
                1,           # biPlanes
                32,          # biBitCount
                0,           # biCompression (BI_RGB)
                s * s * 4,   # biSizeImage
                0, 0, 0, 0,
            )
            pixels = np.ascontiguousarray(bgra[::-1, :, :]).tobytes()
            and_stride = ((s + 31) // 32) * 4
            and_mask = b"\x00" * (and_stride * s)
            entries.append((s, header + pixels + and_mask))

    count = len(entries)
    icondir = struct.pack("<HHH", 0, 1, count)
    offset = 6 + 16 * count
    dir_entries = bytearray()
    payload = bytearray()
    for s, blob in entries:
        wb = 0 if s >= 256 else s
        hb = 0 if s >= 256 else s
        dir_entries += struct.pack(
            "<BBBBHHII",
            wb,
            hb,
            0,
            0,
            1,
            32,
            len(blob),
            offset,
        )
        payload += blob
        offset += len(blob)

    with open(out_path, "wb") as fh:
        fh.write(icondir)
        fh.write(dir_entries)
        fh.write(payload)


def main(src_path: str = DEFAULT_SRC) -> None:
    if not os.path.isfile(src_path):
        raise FileNotFoundError(f"Source artwork not found: {src_path}")
    src = cv2.imread(src_path, cv2.IMREAD_COLOR)
    if src is None:
        raise RuntimeError(f"Could not decode image: {src_path}")

    os.makedirs(ASSETS_DIR, exist_ok=True)

    emblem_52, emblem_128 = _build_emblem(src)
    wordmark = _build_wordmark(src)
    banner = _build_banner(src)
    ico_crop = src[18:364, 339:685].copy()  # tight 346x346 around demon skull

    cv2.imwrite(os.path.join(ASSETS_DIR, "twizted_emblem_52.png"), emblem_52)
    cv2.imwrite(os.path.join(ASSETS_DIR, "twizted_emblem_128.png"), emblem_128)
    cv2.imwrite(os.path.join(ASSETS_DIR, "twizted_wordmark.png"), wordmark)
    cv2.imwrite(os.path.join(ASSETS_DIR, "twizted_banner.png"), banner)
    _pack_ico(ico_crop, os.path.join(ASSETS_DIR, "twizted_icon.ico"))

    print("Generated assets in", ASSETS_DIR)
    for fn in sorted(os.listdir(ASSETS_DIR)):
        p = os.path.join(ASSETS_DIR, fn)
        print(f"  {fn}: {os.path.getsize(p)} bytes")


if __name__ == "__main__":
    arg = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_SRC
    main(arg)
