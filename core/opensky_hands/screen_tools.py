"""
core/opensky_hands/screen_tools.py — On-screen annotations, copy_region, and screen recording.

Adapted from Opensky's `label`, `box`, `line`, `copy_region`, and `record` actions.
All external I/O (mss, clipboard, cv2/VideoWriter, overlay) is injectable for clean testing.
"""
from __future__ import annotations

import io
import time
from pathlib import Path
from typing import Any, Callable, Optional

from PIL import Image

from core.opensky_hands.privacy import ScreenBounds
from ui_annotations import AnnotationSpec


def show_screen_label(
    text: str,
    x: int = 500,
    y: int = 140,
    duration_ms: int = 4000,
    overlay: Any = None,
    bounds: Optional[ScreenBounds] = None,
) -> str:
    """Display a floating on-screen callout label at 0-1000 coordinates."""
    clean = (text or "").strip()
    if not clean:
        return "Provide label text to display."
    ov = overlay
    if ov is None:
        from ui_annotations import get_annotations_overlay
        ov = get_annotations_overlay()
    if ov is not None:
        ov.show_annotation(
            AnnotationSpec(kind="label", text=clean, x=x, y=y, duration_ms=duration_ms),
            bounds or ScreenBounds(),
        )
    return f"Displayed label '{clean}'."


def show_screen_box(
    x: int,
    y: int,
    w: int,
    h: int,
    text: str = "",
    duration_ms: int = 4000,
    overlay: Any = None,
    bounds: Optional[ScreenBounds] = None,
) -> str:
    """Display a floating accent bounding box at 0-1000 coordinates."""
    ov = overlay
    if ov is None:
        from ui_annotations import get_annotations_overlay
        ov = get_annotations_overlay()
    if ov is not None:
        ov.show_annotation(
            AnnotationSpec(kind="box", text=text, x=x, y=y, w=w, h=h, duration_ms=duration_ms),
            bounds or ScreenBounds(),
        )
    return f"Displayed box at ({x}, {y}, {w}x{h})."


def _copy_pil_to_windows_clipboard(image: Image.Image) -> None:
    import win32clipboard

    buf = io.BytesIO()
    image.convert("RGB").save(buf, "BMP")
    dib_data = buf.getvalue()[14:]  # Strip 14-byte BMP file header for CF_DIB
    win32clipboard.OpenClipboard()
    try:
        win32clipboard.EmptyClipboard()
        win32clipboard.SetClipboardData(win32clipboard.CF_DIB, dib_data)
    finally:
        win32clipboard.CloseClipboard()


def copy_screen_region_to_clipboard(
    x: int = 0,
    y: int = 0,
    w: int = 1000,
    h: int = 1000,
    region_capturer: Optional[Callable[[int, int, int, int], Image.Image]] = None,
    clipboard_writer: Optional[Callable[[Image.Image], None]] = None,
) -> str:
    """
    Capture a 0-1000 normalized screen region (default full primary screen)
    and copy it to the system clipboard as an image.
    """
    def _default_capture(nx: int, ny: int, nw: int, nh: int) -> Image.Image:
        import mss
        with mss.mss() as sct:
            mon = sct.monitors[1] if len(sct.monitors) > 1 else sct.monitors[0]
            mw, mh = int(mon["width"]), int(mon["height"])
            left = int(mon["left"]) + max(0, min(mw - 1, round((nx * mw) / 1000)))
            top = int(mon["top"]) + max(0, min(mh - 1, round((ny * mh) / 1000)))
            cw = max(1, min(mw - (left - int(mon["left"])), round((nw * mw) / 1000)))
            ch = max(1, min(mh - (top - int(mon["top"])), round((nh * mh) / 1000)))
            shot = sct.grab({"left": left, "top": top, "width": cw, "height": ch})
            return Image.frombytes("RGB", shot.size, shot.rgb)

    capturer = region_capturer or _default_capture
    writer = clipboard_writer or _copy_pil_to_windows_clipboard
    img = capturer(x, y, w, h)
    writer(img)
    return f"Screenshot copied to clipboard ({img.width}x{img.height})."


def record_screen_clip(
    seconds: int = 5,
    output_dir: Optional[Path] = None,
    fps: int = 10,
) -> str:
    """
    Record a short screen clip to `~/Videos/Spidy-<timestamp>.mp4` (or .gif fallback).
    Clamps duration to 1..30 seconds.
    """
    secs = max(1, min(30, int(seconds)))
    target_dir = Path(output_dir or (Path.home() / "Videos"))
    target_dir.mkdir(parents=True, exist_ok=True)
    stamp = int(time.time())

    import mss
    frames = []
    with mss.mss() as sct:
        mon = sct.monitors[1] if len(sct.monitors) > 1 else sct.monitors[0]
        interval = 1.0 / max(1, fps)
        end_time = time.monotonic() + secs
        while time.monotonic() < end_time:
            t0 = time.monotonic()
            shot = sct.grab(mon)
            frames.append((shot.size, shot.rgb))
            sleep_for = interval - (time.monotonic() - t0)
            if sleep_for > 0:
                time.sleep(sleep_for)

    if not frames:
        return "Screen recording captured no frames."

    size = frames[0][0]
    try:
        import cv2
        import numpy as np

        out_path = target_dir / f"Spidy-{stamp}.mp4"
        fourcc = cv2.VideoWriter_fourcc(*"mp4v")
        writer = cv2.VideoWriter(str(out_path), fourcc, float(fps), size)
        try:
            for _, rgb in frames:
                arr = np.frombuffer(rgb, dtype=np.uint8).reshape((size[1], size[0], 3))
                writer.write(cv2.cvtColor(arr, cv2.COLOR_RGB2BGR))
        finally:
            writer.release()
        return f"Saved {secs}s screen recording to {out_path}."
    except Exception:
        out_path = target_dir / f"Spidy-{stamp}.gif"
        pil_frames = [Image.frombytes("RGB", sz, rgb) for sz, rgb in frames]
        pil_frames[0].save(
            out_path,
            save_all=True,
            append_images=pil_frames[1:],
            duration=int(1000 / max(1, fps)),
            loop=0,
        )
        return f"Saved {secs}s screen recording to {out_path}."
