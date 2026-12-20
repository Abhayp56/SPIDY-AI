"""
core/opensky_hands/uia_bridge.py — Persistent Windows .NET UI Automation Bridge.

Architecture & Design Decisions:
- Adapted from Opensky's `app/controls/windows.js` C#/.NET `ActiveWindow` worker.
- Runs PowerShell + .NET `UIAutomationClient` in a persistent out-of-process worker
  (`CREATE_NO_WINDOW`) so C# `Add-Type` compiles ONCE at startup instead of on
  every snapshot/click (eliminating 2-4s cold-start timeouts).
- Supports `focus`, `snapshot`, `probe` (matches), and `press` (InvokePattern) over
  a single JSON-lines protocol with thread-safe locking and auto-recovery.
"""
from __future__ import annotations

import atexit
import ctypes
import json
import logging
import os
import platform
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from core.opensky_hands.privacy import (
    ALLOWED_ROLES,
    ControlItem,
    FocusInfo,
    ScreenBounds,
    clean_name,
    is_valid_token,
    normalize_controls,
    normalize_focus,
)

logger = logging.getLogger("OpenskyUIABridge")

# Persistent C# + PowerShell UIA worker: compiles ActiveWindow once, emits "ready",
# then serves JSON-lines commands ("focus", "snapshot", "probe") until stdin closes.
_UIA_PS_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
$writer = [IO.StreamWriter]::new([Console]::OpenStandardOutput(), [Text.UTF8Encoding]::new($false))
$writer.AutoFlush = $true
$wpf = [IO.Path]::Combine([Runtime.InteropServices.RuntimeEnvironment]::GetRuntimeDirectory(), 'WPF')
$references = foreach ($lib in 'WindowsBase', 'UIAutomationTypes', 'UIAutomationClient') {
  $file = [IO.Path]::Combine($wpf, $lib + '.dll')
  [void][Reflection.Assembly]::LoadFrom($file)
  $file
}
Import-Module -Name ([IO.Path]::Combine($PSHOME, 'Modules', 'Microsoft.PowerShell.Utility', 'Microsoft.PowerShell.Utility.psd1'))
Add-Type -ReferencedAssemblies $references -TypeDefinition @'
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Windows;
using System.Windows.Automation;

public sealed class ControlInfo {
  public string id, role, name;
  public double x, y, width, height;

  public bool Same(ControlInfo other) {
    return other != null && id == other.id && role == other.role && name == other.name &&
      x == other.x && y == other.y && width == other.width && height == other.height;
  }
}

public sealed class Place {
  public string id;
  public double x, y, width, height;

  public static Place From(Rect box) {
    return box.IsEmpty || box.Width < 1 || box.Height < 1 ? null :
      new Place { x = box.X, y = box.Y, width = box.Width, height = box.Height };
  }
}

public sealed class FocusInfo {
  public string window;
  public Place frame, field;
}

public sealed class ActiveWindow {
  [DllImport("user32.dll")] static extern IntPtr GetForegroundWindow();
  [DllImport("user32.dll")] static extern int GetWindowThreadProcessId(IntPtr window, out int pid);
  [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr window);
  [DllImport("user32.dll")] static extern bool IsWindowEnabled(IntPtr window);
  [DllImport("user32.dll")] static extern bool IsIconic(IntPtr window);
  [DllImport("user32.dll")] static extern IntPtr SetThreadDpiAwarenessContext(IntPtr context);
  [DllImport("user32.dll")] static extern IntPtr GetAncestor(IntPtr window, int flags);
  [DllImport("user32.dll")] static extern IntPtr WindowFromPoint(Pixel point);
  struct Pixel { public int x, y; }

  public string window;
  public List<ControlInfo> controls = new List<ControlInfo>();
  readonly IntPtr handle;
  readonly int owner, self;
  readonly AutomationElement root;
  readonly CacheRequest cache = new CacheRequest();
  readonly TreeWalker walker = TreeWalker.ControlViewWalker;
  readonly Stopwatch timer = Stopwatch.StartNew();
  int remaining = 512;
  AutomationElement target;

  static string Identity(AutomationElement element, string prefix) {
    int[] id = element.GetRuntimeId();
    if (id == null || id.Length == 0) throw new InvalidOperationException();
    using (var sha = SHA256.Create()) {
      var bytes = Encoding.UTF8.GetBytes(prefix + ":" + String.Join(".", id));
      return BitConverter.ToString(sha.ComputeHash(bytes)).Replace("-", "").ToLowerInvariant();
    }
  }

  public ActiveWindow(int self) {
    this.self = self;
    if (SetThreadDpiAwarenessContext(new IntPtr(-4)) == IntPtr.Zero)
      throw new InvalidOperationException();
    handle = GetForegroundWindow();
    GetWindowThreadProcessId(handle, out owner);
    if (self <= 0 || owner == self || owner <= 0 || !Active()) throw new InvalidOperationException();
    root = AutomationElement.FromHandle(handle);
    if (root.Current.ProcessId == self || root.Current.IsPassword || root.Current.IsOffscreen)
      throw new InvalidOperationException();
    using (var app = Process.GetProcessById(owner))
      window = Identity(root, owner + ":" + app.StartTime.Ticks + ":" + handle);
    cache.Add(AutomationElement.ControlTypeProperty);
    cache.Add(AutomationElement.ProcessIdProperty);
    cache.Add(AutomationElement.IsPasswordProperty);
    cache.Add(AutomationElement.IsOffscreenProperty);
    cache.Add(AutomationElement.IsEnabledProperty);
    cache.Add(AutomationElement.BoundingRectangleProperty);
  }

  public bool Active() {
    int pid;
    return handle != IntPtr.Zero && GetForegroundWindow() == handle &&
      GetWindowThreadProcessId(handle, out pid) != 0 && pid == owner &&
      IsWindowVisible(handle) && IsWindowEnabled(handle) && !IsIconic(handle);
  }

  public static FocusInfo Focus(int self) {
    var view = new ActiveWindow(self);
    var info = new FocusInfo {
      window = view.window, frame = Place.From(view.root.Current.BoundingRectangle)
    };
    try {
      var element = AutomationElement.FocusedElement;
      if (element != null && element.Current.ProcessId != self && element.Current.HasKeyboardFocus &&
          !Automation.Compare(element, view.root)) {
        var field = Place.From(element.Current.BoundingRectangle);
        if (field != null) {
          field.id = Identity(element, view.window);
          info.field = field;
        }
      }
    } catch (Exception) {
      info.field = null;
    }
    return view.Active() ? info : null;
  }

  bool Allowed(AutomationElement element) {
    var info = element.Cached;
    var type = info.ControlType;
    return info.ProcessId > 0 && info.ProcessId != self && info.IsEnabled && !info.IsPassword && !info.IsOffscreen &&
      type != ControlType.Spinner && type != ControlType.Window;
  }

  static string Role(ControlType type) {
    if (type == ControlType.Button) return "button";
    if (type == ControlType.Hyperlink) return "link";
    if (type == ControlType.CheckBox) return "checkbox";
    if (type == ControlType.TabItem) return "tab";
    if (type == ControlType.RadioButton) return "radio";
    if (type == ControlType.MenuItem) return "menuitem";
    if (type == ControlType.Edit) return "edit";
    if (type == ControlType.ComboBox) return "combobox";
    return null;
  }

  AutomationElement Hit(int x, int y) {
    var hwnd = WindowFromPoint(new Pixel { x = x, y = y });
    if (hwnd == IntPtr.Zero || GetAncestor(hwnd, 2) != handle) return null;
    var element = AutomationElement.FromPoint(new Point(x, y));
    for (int i = 0; i < 4 && element != null; i++) {
      var type = element.Current.ControlType;
      if (type != ControlType.Text && type != ControlType.Image) return element;
      element = walker.GetParent(element);
    }
    return null;
  }

  ControlInfo Read(AutomationElement element) {
    var info = element.Cached;
    string role = Role(info.ControlType);
    var box = info.BoundingRectangle;
    if (role == null || box.IsEmpty || box.Width < 1 || box.Height < 1) return null;
    int x = checked((int)Math.Floor(box.X + box.Width / 2));
    int y = checked((int)Math.Floor(box.Y + box.Height / 2));
    var hit = Hit(x, y);
    if (hit == null || !Automation.Compare(element, hit)) return null;
    if (role == "button" && (bool)element.GetCurrentPropertyValue(AutomationElement.IsTogglePatternAvailableProperty))
      role = "switch";
    string name = element.Current.Name;
    if (String.IsNullOrWhiteSpace(name) || name.Length > 96) return null;
    return new ControlInfo {
      id = Identity(element, info.ProcessId.ToString()), role = role, name = name,
      x = box.X, y = box.Y, width = box.Width, height = box.Height
    };
  }

  bool Done() {
    return remaining <= 0 || timer.ElapsedMilliseconds >= 600 || controls.Count >= 96;
  }

  public void Walk() { Visit(root, 0); }

  void Visit(AutomationElement parent, int depth) {
    if (depth >= 32 || Done()) return;
    var node = walker.GetFirstChild(parent, cache);
    while (node != null && !Done()) {
      remaining--;
      if (Allowed(node)) {
        var row = Read(node);
        if (row != null) controls.Add(row);
        Visit(node, depth + 1);
      }
      if (Done()) return;
      node = walker.GetNextSibling(node, cache);
    }
  }

  public void Probe(int x, int y) {
    var hit = Hit(x, y);
    if (hit == null) return;
    var node = hit.GetUpdatedCache(cache);
    var ancestor = node;
    for (int depth = 0; depth < 32 && ancestor != null; depth++) {
      if (!Allowed(ancestor)) return;
      ancestor = walker.GetParent(ancestor, cache);
      if (ancestor != null && Automation.Compare(ancestor, root)) {
        var row = Read(node);
        object pattern;
        if (row != null && (row.role != "button" ||
            node.TryGetCurrentPattern(InvokePattern.Pattern, out pattern))) {
          target = node;
          controls.Add(row);
        }
        return;
      }
    }
  }

  public bool Press() {
    object pattern;
    if (target == null || controls.Count != 1 || controls[0].role != "button" ||
        !target.TryGetCurrentPattern(InvokePattern.Pattern, out pattern)) return false;
    var current = target.GetUpdatedCache(cache);
    if (!Allowed(current) || !controls[0].Same(Read(current)) ||
        !current.Current.IsEnabled || !Active()) return false;
    ((InvokePattern)pattern).Invoke();
    return true;
  }

  public string[] Fill(string query, string text) {
    Walk();
    if (!Active()) return new string[] { "inactive", "false", "0", "0" };
    string q = (query ?? "").Trim().ToLowerInvariant();
    AutomationElement match = null;
    ControlInfo matchInfo = null;
    foreach (var c in controls) {
      if ((c.role == "edit" || c.role == "combobox") &&
          (c.name.ToLowerInvariant() == q || c.name.ToLowerInvariant().Contains(q))) {
        matchInfo = c;
        break;
      }
    }
    if (matchInfo == null) return new string[] { "not_found", "false", "0", "0" };
    int cx = checked((int)Math.Floor(matchInfo.x + matchInfo.width / 2));
    int cy = checked((int)Math.Floor(matchInfo.y + matchInfo.height / 2));
    match = Hit(cx, cy);
    if (match == null) return new string[] { "not_found", "false", cx.ToString(), cy.ToString() };
    try { match.SetFocus(); } catch {}
    object vpObj;
    if (match.TryGetCurrentPattern(ValuePattern.Pattern, out vpObj)) {
      var vp = (ValuePattern)vpObj;
      if (!vp.Current.IsReadOnly) {
        vp.SetValue(text ?? "");
        string readback = "";
        try { readback = vp.Current.Value ?? ""; } catch {}
        bool ok = readback == (text ?? "") || (!String.IsNullOrEmpty(text) && readback.Contains(text));
        return new string[] { "value_pattern", ok ? "true" : "false", cx.ToString(), cy.ToString() };
      }
    }
    return new string[] { "needs_paste", "false", cx.ToString(), cy.ToString() };
  }
}
'@
$writer.WriteLine('"ready"')
while ($null -ne ($line = [Console]::ReadLine())) {
  $req = ConvertFrom-Json -InputObject $line
  $cmd = $req.cmd
  if ($cmd -eq 'focus') {
    $focus = $null
    if ($req.self) { try { $focus = [ActiveWindow]::Focus($req.self) } catch {} }
    $writer.WriteLine((ConvertTo-Json -InputObject @{ id = $req.id; focus = $focus } -Depth 4 -Compress))
  }
  elseif ($cmd -eq 'snapshot') {
    try {
      $view = [ActiveWindow]::new($req.self)
      $view.Walk()
      if ($view.Active()) {
        $writer.WriteLine((ConvertTo-Json -InputObject @{ id = $req.id; window = $view.window; controls = $view.controls } -Depth 4 -Compress))
      } else {
        $writer.WriteLine((ConvertTo-Json -InputObject @{ id = $req.id; error = 'inactive' } -Depth 2 -Compress))
      }
    } catch {
      $writer.WriteLine((ConvertTo-Json -InputObject @{ id = $req.id; error = $_.Exception.Message } -Depth 2 -Compress))
    }
  }
  elseif ($cmd -eq 'probe') {
    try {
      $view = [ActiveWindow]::new($req.self)
      if ($req.window -ceq $view.window) {
        $view.Probe($req.x, $req.y)
        $pressed = $false
        if ($req.press) { $pressed = $view.Press() }
        $writer.WriteLine((ConvertTo-Json -InputObject @{ id = $req.id; window = $view.window; controls = $view.controls; pressed = $pressed } -Depth 4 -Compress))
      } else {
        $writer.WriteLine((ConvertTo-Json -InputObject @{ id = $req.id; error = 'window_mismatch' } -Depth 2 -Compress))
      }
    } catch {
      $writer.WriteLine((ConvertTo-Json -InputObject @{ id = $req.id; error = $_.Exception.Message } -Depth 2 -Compress))
    }
  }
  elseif ($cmd -eq 'fill') {
    try {
      $view = [ActiveWindow]::new($req.self)
      $res = $view.Fill($req.query, $req.text)
      $writer.WriteLine((ConvertTo-Json -InputObject @{ id = $req.id; status = $res[0]; confirmed = ($res[1] -eq 'true'); x = [int]$res[2]; y = [int]$res[3] } -Depth 2 -Compress))
    } catch {
      $writer.WriteLine((ConvertTo-Json -InputObject @{ id = $req.id; status = 'error'; confirmed = $false; error = $_.Exception.Message } -Depth 2 -Compress))
    }
  }
  else {
    $writer.WriteLine((ConvertTo-Json -InputObject @{ id = $req.id; error = 'unknown_cmd' } -Depth 2 -Compress))
  }
}
"""


def _default_screen_bounds() -> ScreenBounds:
    """Return DPI-aware primary display bounds on Windows, or 1920x1080 fallback."""
    if platform.system() != "Windows":
        return ScreenBounds()
    try:
        user32 = ctypes.windll.user32
        try:
            prev_ctx = user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))
        except Exception:
            prev_ctx = None
        try:
            w = int(user32.GetSystemMetrics(0))
            h = int(user32.GetSystemMetrics(1))
            if w > 0 and h > 0:
                return ScreenBounds(x=0.0, y=0.0, width=float(w), height=float(h))
        finally:
            if prev_ctx:
                try:
                    user32.SetThreadDpiAwarenessContext(prev_ctx)
                except Exception:
                    pass
    except Exception:
        pass
    return ScreenBounds()


def _default_process_factory() -> subprocess.Popen:
    """Spawn a hidden Windows PowerShell process running the persistent UIA worker."""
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
            "-Mta",
            "-Command",
            _UIA_PS_SCRIPT,
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        encoding="utf-8",
        cwd=str(ps_dir) if ps_dir.exists() else None,
        creationflags=creationflags,
    )


def _validate_raw_control(value: Any) -> Optional[Dict[str, Any]]:
    """Validate a single raw ControlInfo dict from the UIA worker."""
    if not isinstance(value, dict):
        return None
    cid = value.get("id")
    role = value.get("role")
    name = clean_name(value.get("name"))
    if not is_valid_token(cid) or role not in ALLOWED_ROLES or not name:
        return None
    try:
        x = float(value["x"])
        y = float(value["y"])
        w = float(value["width"])
        h = float(value["height"])
    except (KeyError, TypeError, ValueError):
        return None
    if w < 1 or h < 1:
        return None
    return {"id": cid, "name": name, "role": role, "x": x, "y": y, "width": w, "height": h}


def _validate_snapshot(value: Any) -> Optional[Dict[str, Any]]:
    """Validate a raw snapshot JSON payload from the UIA worker."""
    if (
        not isinstance(value, dict)
        or not is_valid_token(value.get("window"))
        or not isinstance(value.get("controls"), list)
        or len(value["controls"]) > 96
    ):
        return None
    controls: List[Dict[str, Any]] = []
    seen_ids = set()
    for raw in value["controls"]:
        item = _validate_raw_control(raw)
        if item is None:
            continue
        if item["id"] in seen_ids:
            return None
        seen_ids.add(item["id"])
        controls.append(item)
    return {"window": value["window"], "controls": controls}


def _same_target(reply: Any, window: str, expected: Dict[str, Any]) -> bool:
    """Return True if probe reply matches the exact expected window and control."""
    if (
        not isinstance(reply, dict)
        or reply.get("window") != window
        or not isinstance(reply.get("controls"), list)
        or len(reply["controls"]) != 1
    ):
        return False
    current = _validate_raw_control(reply["controls"][0])
    if current is None:
        return False
    return all(current.get(k) == expected.get(k) for k in expected)


class _PersistentUIAWorker:
    """Persistent compiled PowerShell UIA worker with startup & query timeouts."""

    def __init__(
        self,
        process_factory: Callable[[], Any],
        startup_timeout: float = 15.0,
        max_failures: int = 3,
    ):
        self._process_factory = process_factory
        self._startup_timeout = startup_timeout
        self._max_failures = max_failures
        self._lock = threading.Lock()
        self._proc: Optional[Any] = None
        self._ready = False
        self._failures = 0
        self._seq = 0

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

    def _ensure_ready_locked(self) -> bool:
        if self._proc is not None and self._proc.poll() is None and self._ready:
            return True
        if self._failures >= self._max_failures:
            return False
        self._close_locked()
        try:
            proc = self._process_factory()
            ready_line = self._readline_with_timeout(proc.stdout, self._startup_timeout)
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
            logger.warning("Failed to start UIA worker: %s", e)
            self._failures += 1
            self._proc = None
            return False

    def warm(self) -> None:
        with self._lock:
            self._ensure_ready_locked()

    def request(self, payload: Dict[str, Any], timeout: float = 2.5) -> Optional[Dict[str, Any]]:
        with self._lock:
            if not self._ensure_ready_locked():
                return None
            assert self._proc is not None
            self._seq += 1
            req_id = self._seq
            body = dict(payload, id=req_id)
            try:
                self._proc.stdin.write(json.dumps(body) + "\n")
                self._proc.stdin.flush()
                raw_line = self._readline_with_timeout(self._proc.stdout, timeout)
                if not raw_line:
                    self._close_locked()
                    return None
                data = json.loads(raw_line)
                if not isinstance(data, dict) or data.get("id") != req_id:
                    self._close_locked()
                    return None
                return data
            except Exception as e:
                logger.debug("UIA worker request failed: %s", e)
                self._close_locked()
                return None

    @staticmethod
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

    def dispose(self) -> None:
        with self._lock:
            self._close_locked()


class UIABridge:
    """
    Windows UI Automation bridge providing control snapshots, focus-lock tracking,
    target verification, and native button invocation.
    """

    def __init__(
        self,
        process_factory: Optional[Callable[[], Any]] = None,
        pid_provider: Callable[[], int] = os.getpid,
        bounds_provider: Callable[[], ScreenBounds] = _default_screen_bounds,
        timeout: float = 2.5,
        startup_timeout: float = 15.0,
        is_windows: Optional[bool] = None,
    ):
        self._is_windows = (platform.system() == "Windows") if is_windows is None else is_windows
        self._process_factory = process_factory or _default_screen_factory_guard(
            _default_process_factory, self._is_windows
        )
        self._pid_provider = pid_provider
        self._bounds_provider = bounds_provider
        self._timeout = timeout
        self._worker = _PersistentUIAWorker(self._process_factory, startup_timeout=startup_timeout)
        atexit.register(self.dispose)

    def warm(self) -> None:
        """Pre-warm the persistent UIA worker in a background daemon thread."""
        if not self._is_windows:
            return
        threading.Thread(
            target=self._worker.warm,
            daemon=True,
            name="UIAWorkerWarm",
        ).start()

    def focus(self, timeout: Optional[float] = None) -> Optional[FocusInfo]:
        """Return opaque FocusInfo for the current foreground window and focused field."""
        if not self._is_windows:
            return None
        reply = self._worker.request(
            {"cmd": "focus", "self": self._pid_provider()},
            timeout=timeout or self._timeout,
        )
        if not reply:
            return None
        return normalize_focus(reply.get("focus"))

    def get_raw_snapshot(self) -> Optional[Dict[str, Any]]:
        """Capture a raw validated UIA snapshot `{window, controls}` of the foreground window."""
        if not self._is_windows:
            return None
        reply = self._worker.request(
            {"cmd": "snapshot", "self": self._pid_provider()},
            timeout=self._timeout,
        )
        if not reply or reply.get("error"):
            return None
        return _validate_snapshot(reply)

    def snapshot(
        self, bounds: Optional[ScreenBounds] = None
    ) -> Tuple[Optional[str], List[ControlItem]]:
        """
        Capture and normalize clickable UI controls for the active foreground window.
        """
        raw = self.get_raw_snapshot()
        if not raw:
            return None, []
        active_bounds = bounds or self._bounds_provider()
        return raw["window"], normalize_controls(raw, active_bounds)

    def matches(self, window: str, control: Dict[str, Any]) -> bool:
        """Verify that `control` is still at its exact position inside `window`."""
        return self._probe(window, control, press=False)

    def press(self, window: str, control: Dict[str, Any]) -> bool:
        """Verify and invoke a UIA button via InvokePattern without moving the mouse."""
        return self._probe(window, control, press=True)

    def fill_control(self, query: str, text: str) -> Dict[str, Any]:
        """
        Focus and fill a matching edit/combobox control via UIA ValuePattern,
        reading back the value to confirm whether it landed.
        """
        if not self._is_windows:
            return {"status": "unsupported", "confirmed": False, "x": 0, "y": 0}
        reply = self._worker.request(
            {
                "cmd": "fill",
                "self": self._pid_provider(),
                "query": str(query or ""),
                "text": str(text or ""),
            },
            timeout=self._timeout,
        )
        if not isinstance(reply, dict):
            return {"status": "error", "confirmed": False, "x": 0, "y": 0}
        return {
            "status": str(reply.get("status", "error")),
            "confirmed": bool(reply.get("confirmed", False)),
            "x": int(reply.get("x", 0) or 0),
            "y": int(reply.get("y", 0) or 0),
        }

    def _probe(self, window: str, control: Dict[str, Any], press: bool) -> bool:
        if not self._is_windows:
            return False
        expected = _validate_raw_control(control)
        if not is_valid_token(window) or expected is None:
            return False
        if press and expected["role"] != "button":
            return False

        reply = self._worker.request(
            {
                "cmd": "probe",
                "self": self._pid_provider(),
                "window": window,
                "x": int(expected["x"] + expected["width"] / 2),
                "y": int(expected["y"] + expected["height"] / 2),
                "press": press,
            },
            timeout=self._timeout,
        )
        if not reply or reply.get("error"):
            return False
        if not _same_target(reply, window, expected):
            return False
        return bool(reply.get("pressed")) if press else True

    def dispose(self) -> None:
        """Terminate the persistent background UIA worker."""
        self._worker.dispose()


def _default_screen_factory_guard(
    factory: Callable[[], Any], is_windows: bool
) -> Callable[[], Any]:
    if is_windows:
        return factory

    def _unsupported() -> Any:
        raise RuntimeError("Windows UIA is only supported on Windows.")

    return _unsupported


_BRIDGE_LOCK = threading.Lock()
_BRIDGE_INSTANCE: Optional[UIABridge] = None


def get_uia_bridge() -> UIABridge:
    """Thread-safe singleton accessor for UIABridge."""
    global _BRIDGE_INSTANCE
    with _BRIDGE_LOCK:
        if _BRIDGE_INSTANCE is None:
            _BRIDGE_INSTANCE = UIABridge()
        return _BRIDGE_INSTANCE
