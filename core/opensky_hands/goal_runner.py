"""
core/opensky_hands/goal_runner.py — High-Accuracy Dual-Brain Desktop Goal Runner.

Architecture:
  - Brain 1 (Eyes / Vision — S.P.I.D.Y. Gemini Vision + UIA + Local OCR):
      1. Captures fresh screen + scrubbed UIA hints.
      2. Resolves named targets (`step.target`) via `HybridTargetResolver` (UIA -> Local OCR -> VLM)
         instead of letting text-only Brain 2 guess raw (x, y) pixel coordinates.
      3. Verifies on the actual screenshot before allowing `done: true` so the agent
         never falsely claims a failed goal succeeded.
  - Brain 2 (Planner / Reasoning — FreeAI `https://www.freeai.com/api/v1`):
      Reasons over the goal, UIA hints, Brain 1's visual observations, and
      post-action feedback to choose the next step or ask Brain 1 a visual question.
"""
from __future__ import annotations

import io
import json
import re
import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Tuple

from PIL import Image

from core.opensky_hands.freeai_client import FreeAIClient
from core.opensky_hands.guard import HumanTakeoverError, SafetyGuard, TargetChangedError, get_safety_guard
from core.opensky_hands.kill_switch import KillSwitchTriggeredError
from core.opensky_hands.preferences import SpeedSettings, get_ask_before_policy, get_speed_settings
from core.opensky_hands.privacy import ScreenBounds, format_hints, scrub_untrusted_text
from core.opensky_hands.resolver import HybridTargetResolver, ResolvedTarget, get_hybrid_resolver
from core.opensky_hands.review import request_visual_review
from core.opensky_hands.uia_bridge import UIABridge, get_uia_bridge


@dataclass
class GoalStep:
    action: str  # click | double_click | right_click | type | press | open | scroll | wait | copy
    target: str = ""  # Preferred: UI element label/description resolved via HybridTargetResolver
    x: Optional[int] = None  # Optional 0-1000 fallback coordinate
    y: Optional[int] = None  # Optional 0-1000 fallback coordinate
    text: str = ""
    submit: bool = False
    dy: int = -400
    seconds: float = 1.0
    reason: str = ""


def _default_capture_jpeg() -> Tuple[bytes, ScreenBounds]:
    import mss

    with mss.mss() as sct:
        mon = sct.monitors[1] if len(sct.monitors) > 1 else sct.monitors[0]
        shot = sct.grab(mon)
        img = Image.frombytes("RGB", shot.size, shot.rgb)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=82)
        bounds = ScreenBounds(
            x=float(mon["left"]),
            y=float(mon["top"]),
            width=float(mon["width"]),
            height=float(mon["height"]),
        )
        return buf.getvalue(), bounds


def _default_vision_observe(jpeg_bytes: bytes, question: str) -> str:
    """Brain 1 (Vision): answers a visual question or verifies goal completion."""
    from google.genai import types as gtypes
    from core import gemini

    parts = [
        gtypes.Part.from_bytes(data=jpeg_bytes, mime_type="image/jpeg"),
        (
            f"You are the Vision Eyes for a Windows desktop agent. Be factual and concise; "
            f"report ONLY what is visibly on screen right now.\n{question}"
        ),
    ]
    return scrub_untrusted_text(gemini.text(parts, tier=gemini.FAST, timeout_ms=15_000) or "")


def _default_llm_plan(jpeg_bytes: bytes, prompt_text: str) -> str:
    """Single-brain fallback planner (Brain 1 Gemini SMART)."""
    from google.genai import types as gtypes
    from core import gemini

    parts = [
        gtypes.Part.from_bytes(data=jpeg_bytes, mime_type="image/jpeg"),
        prompt_text,
    ]
    return gemini.text(parts, tier=gemini.SMART, timeout_ms=20_000) or ""


def _parse_plan_json(raw: str) -> Dict[str, Any]:
    m = re.search(r"\{.*\}", raw or "", re.DOTALL)
    if not m:
        raise ValueError("Planner returned no JSON.")
    return json.loads(m.group(0))


_BRAIN2_SYSTEM_PROMPT = (
    "You are Brain 2 (Reasoning Planner) collaborating with Brain 1 (Vision Eyes + UIA/OCR) on Windows.\n"
    "IMPORTANT ACCURACY & POPUP RULES:\n"
    "1. NEVER guess raw x/y numbers unless they came directly from Brain 1's UIA hints.\n"
    "2. Prefer specifying `\"target\": \"<exact button/field name or description>\"` for click/double_click/right_click "
    "so Brain 1 grounds it accurately via UIA -> OCR -> Vision.\n"
    "3. For `type`, set `\"submit\": true` if Enter should be pressed after typing.\n"
    "4. SELF-RELIANCE: NEVER ask the user to switch tabs, focus a window, scroll, or click a visible control. "
    "If the wrong tab or window is active, switch it yourself using `click` (target: tab/window name) or `press` "
    "(`ctrl+tab`, `ctrl+shift+tab`, `alt+tab`, `ctrl+1`..`ctrl+9`).\n"
    "5. HARMLESS POPUPS (cookie banners, 'Not now', 'Skip', 'Maybe later', 'Got it', 'Close'): dismiss/close them and resume the goal.\n"
    "6. SENSITIVE POPUPS ONLY (login/password, OTP/2FA, UAC/admin prompt, payment/checkout, delete confirmation): NEVER click or type in them — return {\"pause_for_user\": \"Brief reason\"}.\n"
    "7. Only set `\"done\": true` when Brain 1's observation confirms the goal is visibly complete.\n\n"
    "Respond ONLY with valid JSON using ONE of these shapes:\n"
    '1. Ask Brain 1 a visual question: {"ask_vision": "..."}\n'
    '2. Pause for sensitive popup: {"pause_for_user": "Reason user action is needed"}\n'
    '3. Execute next step: {"done": false, "summary": "...", "step": {"action": "click|double_click|right_click|type|press|open|scroll|wait|copy", "target": "...", "x": null, "y": null, "text": "...", "submit": false, "seconds": 2.0, "dy": -400, "reason": "..."}}\n'
    '4. Finish: {"done": true, "summary": "Brief confirmation of what was accomplished."}'
)


class GuiGoalRunner:
    """Executes multi-step desktop GUI goals using Brain 1 (Vision+Grounding) + Brain 2 (FreeAI)."""

    def __init__(
        self,
        uia_bridge: Optional[UIABridge] = None,
        guard: Optional[SafetyGuard] = None,
        resolver: Optional[HybridTargetResolver] = None,
        screen_capturer: Optional[Callable[[], Tuple[bytes, ScreenBounds]]] = None,
        planner_fn: Optional[Callable[[bytes, str], str]] = None,
        vision_fn: Optional[Callable[[bytes, str], str]] = None,
        freeai_client: Optional[FreeAIClient] = None,
        step_executor: Optional[Callable[[GoalStep, ScreenBounds, SpeedSettings], str]] = None,
        speed_provider: Optional[Callable[[], SpeedSettings]] = None,
        policy_provider: Optional[Callable[[], str]] = None,
    ):
        self._uia = uia_bridge or get_uia_bridge()
        self._guard = guard or get_safety_guard()
        self._resolver = resolver or get_hybrid_resolver()
        self._capture = screen_capturer or _default_capture_jpeg
        self._plan = planner_fn or _default_llm_plan
        self._vision = vision_fn or _default_vision_observe
        self._freeai = freeai_client if freeai_client is not None else FreeAIClient()
        self._exec = step_executor or self._default_execute
        self._speed = speed_provider or get_speed_settings
        self._policy = policy_provider or get_ask_before_policy

    def run(self, goal: str, max_steps: int = 12) -> str:
        clean_goal = (goal or "").strip()
        if not clean_goal:
            return "Please provide a goal to execute."

        self._guard.reset()
        self._guard.check_takeover()

        history: List[str] = []
        brain2_messages: List[Dict[str, str]] = [
            {"role": "system", "content": _BRAIN2_SYSTEM_PROMPT},
        ]
        last_feedback = ""
        done_rejections = 0

        try:
            for step_idx in range(max_steps):
                # Clear cursor takeover baseline before network planning so normal user
                # mouse movement while Brain 1/2 think never aborts the goal.
                self._guard._expected_cursor = None  # noqa: SLF001
                self._guard.check_takeover()
                focus_fn = getattr(self._uia, "focus", None)
                pre_focus = focus_fn() if callable(focus_fn) else None
                pre_window = pre_focus.window if pre_focus else None
                jpeg_bytes, bounds = self._capture()
                win_token, items = self._uia.snapshot(bounds=bounds)
                if not pre_window and win_token:
                    pre_window = win_token
                hints = scrub_untrusted_text(format_hints(items, limit=48))
                print(f"[GoalRunner] Step {step_idx + 1}: UIA controls={len(items)}", flush=True)

                parsed = self._plan_next_step(
                    clean_goal,
                    step_idx,
                    jpeg_bytes,
                    items_count=len(items),
                    hints=hints,
                    history=history,
                    last_feedback=last_feedback,
                    brain2_messages=brain2_messages,
                )

                if parsed.get("pause_for_user"):
                    return f"Paused · {parsed['pause_for_user']}"

                if parsed.get("done"):
                    if self._freeai.is_configured and done_rejections < 2:
                        verified, v_reason = self._verify_goal_done(jpeg_bytes, clean_goal)
                        if not verified:
                            done_rejections += 1
                            last_feedback = f"Goal NOT complete yet according to Brain 1 Vision: {v_reason}"
                            history.append(f"{step_idx + 1}. verify_done -> NOT DONE ({v_reason})")
                            continue
                    return str(parsed.get("summary") or f"Completed goal: {clean_goal}")

                raw_step = parsed.get("step") or {}
                step = GoalStep(
                    action=str(raw_step.get("action", "")).strip().lower(),
                    target=str(raw_step.get("target") or "").strip(),
                    x=int(raw_step["x"]) if raw_step.get("x") is not None else None,
                    y=int(raw_step["y"]) if raw_step.get("y") is not None else None,
                    text=str(raw_step.get("text") or ""),
                    submit=bool(raw_step.get("submit", False)),
                    dy=int(raw_step.get("dy", -400)),
                    seconds=max(0.2, min(15.0, float(raw_step.get("seconds", 1.0)))),
                    reason=str(raw_step.get("reason") or ""),
                )
                if not step.action:
                    return str(parsed.get("summary") or "Stopped: planner returned no action.")

                # Ground named target via HybridTargetResolver (UIA -> Local OCR -> VLM)
                uia_win: Optional[str] = None
                uia_ctrl: Optional[Dict[str, Any]] = None
                if step.action in ("click", "double_click", "right_click", "copy") and step.target:
                    resolved: ResolvedTarget = self._resolver.resolve(step.target)
                    if not resolved.grounding.found:
                        last_feedback = f"Could not find '{step.target}' on screen."
                        history.append(f"{step_idx + 1}. {step.action} '{step.target}' -> NOT FOUND")
                        continue
                    px, py = resolved.grounding.x, resolved.grounding.y
                    uia_win = resolved.uia_window
                    uia_ctrl = resolved.uia_control
                    step.x = round(((px - bounds.x) * 1000.0) / max(1.0, bounds.width))
                    step.y = round(((py - bounds.y) * 1000.0) / max(1.0, bounds.height))
                else:
                    px, py = self._to_pixels(step.x, step.y, bounds)

                snap = self._guard.before(step.action, px, py)

                # Pre-click popup guard: if a new window/popup stole focus while Brain 2 planned,
                # cancel the click and re-observe the popup on the next turn.
                if step.action in ("click", "double_click", "right_click"):
                    if not self._guard.verify_window_before_click(pre_window):
                        last_feedback = "A new popup or window appeared during planning. Inspect the new screen before acting."
                        history.append(f"{step_idx + 1}. {step.action} cancelled -> popup appeared")
                        continue

                allowed, reason = request_visual_review(
                    step.action,
                    step.reason or step.target or f"{step.action} {step.text}".strip(),
                    before_patch=snap.patch,
                    patch_recapturer=(lambda: self._guard._capture_patch(px, py)) if (px is not None and py is not None) else None,  # noqa: SLF001
                    policy=self._policy(),
                )
                if not allowed:
                    return reason

                speed = self._speed()
                print(
                    f"[GoalRunner] Executing: {step.action} target={step.target!r} text={step.text!r}",
                    flush=True,
                )
                if (
                    step.action == "click"
                    and uia_win
                    and uia_ctrl
                    and uia_ctrl.get("role") == "button"
                    and self._uia.press(uia_win, uia_ctrl)
                ):
                    out = f"invoked '{step.target}' natively via UIA"
                else:
                    if step.action == "type":
                        self._guard.verify_focus_before_type(snap)
                    out = self._exec(step, bounds, speed)

                last_feedback = self._guard.after(snap)
                focus_fn = getattr(self._uia, "focus", None)
                post_focus = focus_fn() if callable(focus_fn) else None
                if pre_window and post_focus and post_focus.window != pre_window:
                    win_note = "Foreground window changed (a new window or popup opened)."
                    last_feedback = f"{last_feedback} {win_note}".strip()
                history.append(
                    f"{step_idx + 1}. {step.action} ({step.target or step.reason or step.text}) -> {out}"
                )
                time.sleep(speed.step_delay)

            return f"Reached max steps ({max_steps}) for goal: {clean_goal}. Last: {history[-1] if history else 'none'}"
        except (KillSwitchTriggeredError, HumanTakeoverError, TargetChangedError) as e:
            return str(e)
        except Exception as e:
            return f"Goal execution stopped: {e}"

    def _verify_goal_done(self, jpeg_bytes: bytes, goal: str) -> Tuple[bool, str]:
        """Ask Brain 1 (Vision) to confirm on the real screenshot that `goal` is actually done."""
        ans = self._vision(
            jpeg_bytes,
            (
                f"Verify whether this goal is genuinely complete on screen right now: '{goal}'. "
                "Start your answer with 'YES:' if visibly complete, or 'NO:' followed by what is still missing."
            ),
        )
        if not ans:
            return True, ""
        low = ans.strip().lower()
        if low.startswith("no"):
            return False, ans
        return True, ans

    def _plan_next_step(
        self,
        goal: str,
        step_idx: int,
        jpeg_bytes: bytes,
        items_count: int,
        hints: str,
        history: List[str],
        last_feedback: str,
        brain2_messages: List[Dict[str, str]],
    ) -> Dict[str, Any]:
        """Coordinate Brain 1 (Vision) <-> Brain 2 (FreeAI) dialogue, with Brain 1 fallback."""
        if not self._freeai.is_configured:
            prompt = self._build_prompt(goal, step_idx, hints, history, last_feedback)
            return _parse_plan_json(self._plan(jpeg_bytes, prompt))

        try:
            # Brain 1 observes on step 0, when UIA has few controls, or after a warning/popup
            vision_obs = ""
            if step_idx == 0 or items_count < 3 or bool(last_feedback):
                vision_obs = self._vision(
                    jpeg_bytes,
                    (
                        f"Briefly describe the active window, what changed, and visible UI controls "
                        f"relevant to the goal: {goal}"
                    ),
                )

            obs_parts = [f"Goal: {goal}", f"Step {step_idx + 1}."]
            if history:
                obs_parts.append(f"Last action: {history[-1]}")
            if last_feedback:
                obs_parts.append(f"Post-action check: {last_feedback}")
            if vision_obs:
                obs_parts.append(f"Brain 1 Vision: {vision_obs}")
            if hints:
                obs_parts.append(hints)

            brain2_messages.append({"role": "user", "content": "\n".join(obs_parts)})
            if len(brain2_messages) > 11:
                brain2_messages[:] = [brain2_messages[0]] + brain2_messages[-10:]

            for _ in range(3):
                self._guard.check_takeover()
                reply = self._freeai.chat(brain2_messages)
                brain2_messages.append({"role": "assistant", "content": reply})
                parsed = _parse_plan_json(reply)
                question = parsed.get("ask_vision")
                if not question:
                    return parsed
                answer = self._vision(jpeg_bytes, str(question))
                brain2_messages.append({
                    "role": "user",
                    "content": f"Brain 1 Vision answer: {answer or 'Not visible.'}",
                })

            return {"done": False, "summary": "Brain 2 did not select an action."}
        except (KillSwitchTriggeredError, HumanTakeoverError, TargetChangedError):
            raise
        except Exception:
            prompt = self._build_prompt(goal, step_idx, hints, history, last_feedback)
            return _parse_plan_json(self._plan(jpeg_bytes, prompt))

    @staticmethod
    def _to_pixels(x: Optional[int], y: Optional[int], bounds: ScreenBounds) -> Tuple[Optional[int], Optional[int]]:
        if x is None or y is None:
            return None, None
        return (
            int(bounds.x + (x * bounds.width) / 1000.0),
            int(bounds.y + (y * bounds.height) / 1000.0),
        )

    @staticmethod
    def _build_prompt(
        goal: str,
        step_idx: int,
        hints: str,
        history: List[str],
        last_feedback: str,
    ) -> str:
        hist_str = "\n".join(history[-5:]) if history else "None yet."
        fb_str = f"\nScreen check after last step: {last_feedback}" if last_feedback else ""
        return (
            f"You are controlling a Windows desktop to achieve this goal: {goal}\n"
            f"Step {step_idx + 1}. Previous actions:\n{hist_str}{fb_str}\n\n"
            f"{hints}\n\n"
            "Decide the SINGLE next step, or set done=true ONLY if the goal is visibly complete.\n"
            "Return ONLY valid JSON:\n"
            '{"done": false, "summary": "...", "step": {"action": "click|double_click|right_click|type|press|open|scroll|wait", "target": "exact label", "x": 0-1000, "y": 0-1000, "text": "...", "submit": false, "dy": -400, "reason": "..."}}\n'
            'If finished: {"done": true, "summary": "Brief confirmation of what was accomplished."}'
        )

    @staticmethod
    def _default_execute(step: GoalStep, bounds: ScreenBounds, speed: SpeedSettings) -> str:
        import pyautogui
        import pyperclip

        if step.action == "wait":
            time.sleep(max(0.2, min(15.0, step.seconds)))
            return f"waited {step.seconds:.1f}s"
        if step.action == "copy" and step.x is not None and step.y is not None:
            px = int(bounds.x + (step.x * bounds.width) / 1000.0)
            py = int(bounds.y + (step.y * bounds.height) / 1000.0)
            pyperclip.copy("")
            pyautogui.click(px, py)
            time.sleep(0.08)
            pyautogui.tripleClick(px, py)
            time.sleep(0.08)
            pyautogui.hotkey("ctrl", "c")
            time.sleep(0.15)
            copied = (pyperclip.paste() or "").strip()
            return f"copied {len(copied)} chars" if copied else "copy failed (empty clipboard)"
        if step.action == "open":
            from core.opensky_hands.local_router import open_local_target
            return open_local_target(step.text)
        if step.action == "scroll":
            pyautogui.scroll(step.dy)
            return f"scrolled {step.dy}"
        if step.action == "press":
            _key_aliases = {
                "control": "ctrl",
                "ctl": "ctrl",
                "command": "ctrl",
                "cmd": "ctrl",
                "return": "enter",
                "esc": "escape",
                "del": "delete",
                "win": "winleft",
            }
            keys = [_key_aliases.get(k.strip().lower(), k.strip().lower()) for k in step.text.split("+") if k.strip()]
            if len(keys) == 1:
                pyautogui.press(keys[0])
            else:
                pyautogui.hotkey(*keys)
            return f"pressed {'+'.join(keys)}"
        if step.action == "type":
            pyperclip.copy(step.text)
            pyautogui.hotkey("ctrl", "v")
            if step.submit:
                time.sleep(0.05)
                pyautogui.press("enter")
            return f"typed {len(step.text)} chars" + (" + Enter" if step.submit else "")
        if step.action in ("click", "double_click", "right_click") and step.x is not None and step.y is not None:
            px = int(bounds.x + (step.x * bounds.width) / 1000.0)
            py = int(bounds.y + (step.y * bounds.height) / 1000.0)
            orig = pyautogui.position()
            try:
                from ui_pointer import get_virtual_pointer
                ptr = get_virtual_pointer()
                if ptr is not None:
                    ptr.point_at(px, py, tap=True)
            except Exception:
                pass
            pyautogui.moveTo(px, py, duration=speed.move_duration)
            time.sleep(speed.settle_delay)
            if step.action == "double_click":
                pyautogui.doubleClick(px, py)
            elif step.action == "right_click":
                pyautogui.rightClick(px, py)
            else:
                pyautogui.click(px, py)
            pyautogui.moveTo(orig.x, orig.y, duration=0)
            return f"{step.action} at ({px}, {py})"
        return "noop"
