"""
core/opensky_hands/ocr.py — Local on-device OCR engine and unambiguous label matcher.

Architecture & Design Decisions:
- Adapted from Opensky's `app/pointing.js` (`matchLabel` + persistent worker pool).
- Uses Windows 10/11 built-in `Windows.Media.Ocr.OcrEngine` via a persistent hidden
  PowerShell WinRT worker — zero external pip dependencies, no cloud calls, and
  fast repeated inference after initial warm-up.
- Follows Dependency Injection: accepts a custom `process_factory` or `ocr_provider`
  callable so unit tests run deterministically without OS processes.
"""
from __future__ import annotations

import atexit
import json
import logging
import os
import platform
import re
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, List, Optional, Tuple

logger = logging.getLogger("OpenskyLocalOCR")

_WIN_OCR_PS_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Media.Ocr.OcrEngine, Windows.Media.Ocr, ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType=WindowsRuntime]
$null = [Windows.Storage.StorageFile, Windows.Storage, ContentType=WindowsRuntime]

$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
  $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
  $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
})[0]

function Await-WinRT($WinRtTask, $ResultType) {
  $netTask = $asTaskGeneric.MakeGenericMethod($ResultType).Invoke($null, @($WinRtTask))
  $netTask.Wait(-1) | Out-Null
  return $netTask.Result
}

$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
$writer = [IO.StreamWriter]::new([Console]::OpenStandardOutput(), [Text.UTF8Encoding]::new($false))
$writer.AutoFlush = $true
$writer.WriteLine('"ready"')

while ($null -ne ($line = [Console]::ReadLine())) {
  $req = ConvertFrom-Json -InputObject $line
  $out = @{ id = $req.id; lines = @() }
  try {
    if ($null -ne $engine -and (Test-Path $req.path)) {
      $file = Await-WinRT ([Windows.Storage.StorageFile]::GetFileFromPathAsync($req.path)) ([Windows.Storage.StorageFile])
      $stream = Await-WinRT ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
      $decoder = Await-WinRT ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
      $bitmap = Await-WinRT ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
      $result = Await-WinRT ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
      $lines = @()
      foreach ($ocrLine in $result.Lines) {
        $words = @()
        foreach ($w in $ocrLine.Words) {
          $r = $w.BoundingRect
          $words += @{
            text = $w.Text
            left = [int][Math]::Floor($r.X)
            top = [int][Math]::Floor($r.Y)
            right = [int][Math]::Ceiling($r.X + $r.Width)
            bottom = [int][Math]::Ceiling($r.Y + $r.Height)
          }
        }
        $lines += @{ text = $ocrLine.Text; words = $words }
      }
      $out.lines = $lines
      $stream.Dispose()
    }
  } catch {
    $out.error = $_.Exception.Message
  }
  $writer.WriteLine((ConvertTo-Json -InputObject $out -Depth 5 -Compress))
}
"""


@dataclass(frozen=True)
class OCRWord:
    """Single recognized word with pixel bounding box."""
    text: str
    left: int
    top: int
    right: int
    bottom: int


@dataclass(frozen=True)
class OCRLine:
    """Single recognized line containing ordered OCRWord items."""
    text: str
    words: List[OCRWord] = field(default_factory=list)


def _clean_ocr_text(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


def match_ocr_label(
    lines: List[OCRLine],
    target: str,
    width: int,
    height: int,
) -> Optional[Tuple[int, int]]:
    """
    Find an unambiguous single OCR line matching `target`.

    Adapted from Opensky's `matchLabel()` in `app/pointing.js`:
      - Normalizes punctuation and strips leading "the " and trailing
        " button" / " tab" / " link" suffixes.
      - Returns (x_norm, y_norm) in 0-1000 coordinates ONLY when exactly one
        line matches; returns None for 0 or >=2 matches.
    """
    if width <= 0 or height <= 0 or not isinstance(target, str):
        return None
    full = re.sub(r"^the ", "", _clean_ocr_text(target))
    stripped = re.sub(r" (?:button|tab|link|icon)$", "", full).strip()
    if len(stripped) < 2:
        return None
    names = {full, stripped}

    matches: List[Tuple[int, int]] = []
    for line in lines:
        words = [w for w in line.words if _clean_ocr_text(w.text)]
        if not words:
            continue
        joined = " ".join(_clean_ocr_text(w.text) for w in words)
        if joined in names:
            left = min(w.left for w in words)
            right = max(w.right for w in words)
            top = min(w.top for w in words)
            bottom = max(w.bottom for w in words)
            x_norm = round(500.0 * (left + right) / width)
            y_norm = round(500.0 * (top + bottom) / height)
            if 0 <= x_norm <= 1000 and 0 <= y_norm <= 1000:
                matches.append((x_norm, y_norm))

    return matches[0] if len(matches) == 1 else None


def _default_ocr_process_factory() -> subprocess.Popen:
    system_root = os.environ.get("SystemRoot", r"C:\Windows")
    ps_dir = Path(system_root) / "System32" / "WindowsPowerShell" / "v1.0"
    ps_exe = ps_dir / "powershell.exe"
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return subprocess.Popen(
        [
            str(ps_exe),
            "-NoLogo",
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            _WIN_OCR_PS_SCRIPT,
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        encoding="utf-8",
        cwd=str(ps_dir) if ps_dir.exists() else None,
        creationflags=creationflags,
    )


def _readline_with_timeout(stream: Any, timeout: float) -> str:
    result: List[str] = []

    def _read() -> None:
        try:
            result.append(stream.readline())
        except Exception:
            result.append("")

    t = threading.Thread(target=_read, daemon=True)
    t.start()
    t.join(timeout=max(0.05, timeout))
    return result[0] if (not t.is_alive() and result) else ""


class LocalOCREngine:
    """
    Persistent local OCR engine backed by Windows.Media.Ocr (or an injected provider).
    """

    def __init__(
        self,
        process_factory: Optional[Callable[[], Any]] = None,
        ocr_provider: Optional[Callable[[bytes], List[OCRLine]]] = None,
        is_windows: Optional[bool] = None,
        timeout: float = 3.0,
    ):
        self._is_windows = (platform.system() == "Windows") if is_windows is None else is_windows
        self._process_factory = process_factory or _default_ocr_process_factory
        self._ocr_provider = ocr_provider
        self._timeout = timeout
        self._lock = threading.Lock()
        self._proc: Optional[Any] = None
        self._ready = False
        self._seq = 0
        self._failures = 0
        atexit.register(self.dispose)

    def recognize_png_bytes(self, png_bytes: bytes) -> List[OCRLine]:
        """Run local OCR on raw PNG bytes and return recognized OCRLine objects."""
        if self._ocr_provider is not None:
            return self._ocr_provider(png_bytes)
        if not self._is_windows or not png_bytes:
            return []

        tmp_path: Optional[Path] = None
        try:
            with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp:
                tmp.write(png_bytes)
                tmp_path = Path(tmp.name)
            return self.recognize_file(str(tmp_path))
        finally:
            if tmp_path is not None:
                try:
                    tmp_path.unlink(missing_ok=True)
                except Exception:
                    pass

    def recognize_file(self, image_path: str) -> List[OCRLine]:
        """Run local OCR on an image file path."""
        if not self._is_windows or not image_path:
            return []

        with self._lock:
            if not self._ensure_started_locked():
                return []
            assert self._proc is not None
            self._seq += 1
            req_id = self._seq
            try:
                self._proc.stdin.write(json.dumps({"id": req_id, "path": image_path}) + "\n")
                self._proc.stdin.flush()
                raw = _readline_with_timeout(self._proc.stdout, self._timeout)
                if not raw:
                    self._close_locked()
                    return []
                data = json.loads(raw)
                if data.get("id") != req_id:
                    self._close_locked()
                    return []
                return self._parse_lines(data.get("lines", []))
            except Exception as e:
                logger.debug("Local OCR request failed: %s", e)
                self._close_locked()
                return []

    @staticmethod
    def _parse_lines(raw_lines: Any) -> List[OCRLine]:
        parsed: List[OCRLine] = []
        if not isinstance(raw_lines, list):
            return parsed
        for rl in raw_lines:
            if not isinstance(rl, dict):
                continue
            words: List[OCRWord] = []
            for rw in rl.get("words", []):
                if not isinstance(rw, dict):
                    continue
                try:
                    words.append(
                        OCRWord(
                            text=str(rw["text"]),
                            left=int(rw["left"]),
                            top=int(rw["top"]),
                            right=int(rw["right"]),
                            bottom=int(rw["bottom"]),
                        )
                    )
                except (KeyError, TypeError, ValueError):
                    continue
            parsed.append(OCRLine(text=str(rl.get("text", "")), words=words))
        return parsed

    def _ensure_started_locked(self) -> bool:
        if self._proc is not None and self._proc.poll() is None and self._ready:
            return True
        if self._failures >= 3:
            return False
        self._close_locked()
        try:
            proc = self._process_factory()
            ready_line = _readline_with_timeout(proc.stdout, max(5.0, self._timeout))
            if ready_line.strip() != '"ready"':
                self._failures += 1
                try:
                    proc.kill()
                except Exception:
                    pass
                return False
            self._proc = proc
            self._ready = True
            self._failures = 0
            return True
        except Exception as e:
            logger.debug("Failed to start LocalOCREngine: %s", e)
            self._failures += 1
            return False

    def _close_locked(self) -> None:
        proc = self._proc
        self._proc = None
        self._ready = False
        if proc is not None:
            try:
                if proc.stdin:
                    proc.stdin.close()
            except Exception:
                pass
            try:
                if proc.poll() is None:
                    proc.kill()
            except Exception:
                pass

    def dispose(self) -> None:
        with self._lock:
            self._close_locked()
