"""
core/opensky_hands — Opensky-inspired local-first desktop hands for S.P.I.D.Y. AI.

Phase 1 provides:
  - privacy: Local scrubbing of sensitive control names and 0-1000 coordinate normalization.
  - uia_bridge: Persistent Windows .NET UI Automation bridge for control snapshots,
    focus-lock tracking, and verified native button invocation.
"""
from __future__ import annotations

from core.opensky_hands.act_in_app import DesktopBatchEngine, get_batch_engine
from core.opensky_hands.freeai_client import (
    FreeAIClient,
    get_freeai_key,
    get_freeai_model,
)
from core.opensky_hands.goal_runner import GoalStep, GuiGoalRunner
from core.opensky_hands.guard import (
    GuardSnapshot,
    HumanTakeoverError,
    SafetyGuard,
    TargetChangedError,
    focus_preserved,
    get_safety_guard,
    patches_match,
)
from core.opensky_hands.kill_switch import (
    DoubleEscMonitor,
    KillSwitch,
    KillSwitchTriggeredError,
    get_kill_switch,
)
from core.opensky_hands.local_router import (
    LocalRouter,
    LocalRouteResult,
    get_local_router,
    open_local_target,
)
from core.opensky_hands.loop_guard import (
    FAIL_LIMIT,
    LOOP_LIMIT,
    LoopGuard,
    get_loop_guard,
)
from core.opensky_hands.numbers import (
    BadgePoint,
    NumberedControlsManager,
    compute_badge_layout,
    get_numbered_manager,
    parse_number_command,
)
from core.opensky_hands.ocr import (
    LocalOCREngine,
    OCRLine,
    OCRWord,
    match_ocr_label,
)
from core.opensky_hands.preferences import (
    SpeedSettings,
    get_ask_before_policy,
    get_speed_settings,
    resolve_preferred_app,
)
from core.opensky_hands.privacy import (
    ALLOWED_ROLES,
    ControlItem,
    FocusInfo,
    Place,
    ScreenBounds,
    clean_name,
    find_label,
    format_hints,
    has_prompt_injection,
    is_valid_token,
    normalize_controls,
    normalize_focus,
    scrub_untrusted_text,
)
from core.opensky_hands.resolver import (
    HybridTargetResolver,
    ResolvedTarget,
    get_hybrid_resolver,
)
from core.opensky_hands.review import (
    classify_action_risk,
    needs_review,
    request_visual_review,
)
from core.opensky_hands.screen_tools import (
    copy_screen_region_to_clipboard,
    record_screen_clip,
    show_screen_box,
    show_screen_label,
)
from core.opensky_hands.uia_bridge import UIABridge, get_uia_bridge
from core.opensky_hands.workflows import (
    CompiledWorkflow,
    WorkflowStep,
    WorkflowStore,
    bind_workflow,
    compile_workflow,
)

__all__ = [
    "ALLOWED_ROLES",
    "BadgePoint",
    "CompiledWorkflow",
    "ControlItem",
    "DoubleEscMonitor",
    "FocusInfo",
    "FreeAIClient",
    "GoalStep",
    "GuardSnapshot",
    "GuiGoalRunner",
    "HumanTakeoverError",
    "HybridTargetResolver",
    "KillSwitch",
    "KillSwitchTriggeredError",
    "LocalOCREngine",
    "LocalRouteResult",
    "LocalRouter",
    "NumberedControlsManager",
    "OCRLine",
    "OCRWord",
    "Place",
    "ResolvedTarget",
    "SafetyGuard",
    "ScreenBounds",
    "SpeedSettings",
    "TargetChangedError",
    "UIABridge",
    "WorkflowStep",
    "WorkflowStore",
    "bind_workflow",
    "clean_name",
    "classify_action_risk",
    "compile_workflow",
    "compute_badge_layout",
    "copy_screen_region_to_clipboard",
    "find_label",
    "focus_preserved",
    "format_hints",
    "get_ask_before_policy",
    "get_freeai_key",
    "get_freeai_model",
    "get_hybrid_resolver",
    "get_kill_switch",
    "get_local_router",
    "get_numbered_manager",
    "get_safety_guard",
    "get_speed_settings",
    "get_uia_bridge",
    "has_prompt_injection",
    "is_valid_token",
    "match_ocr_label",
    "needs_review",
    "normalize_controls",
    "normalize_focus",
    "open_local_target",
    "parse_number_command",
    "patches_match",
    "record_screen_clip",
    "request_visual_review",
    "resolve_preferred_app",
    "scrub_untrusted_text",
    "show_screen_box",
    "show_screen_label",
]
