"""Background Visual Explanation Companion for S.P.I.D.Y. AI.

Architecture (SOLID / Single Responsibility / Dependency Injection):
- Separates visual deck composition from Gemini Live's streaming audio loop so
  S.P.I.D.Y. never sacrifices spoken explanation depth or card quality.
- Detects explanation intents (`should_auto_explain`) from user questions, builds
  1-4 rich ASTRA-style cards (`card`, `flow`, `draw`, `table`, `list`, `note`) via
  `core.gemini.as_json` (fast REST/Live ladder) with `FreeAIClient` fallback,
  and displays them sequentially via `ExplainCardsOverlay.show_cards`.
- Also enriches sparse explicit `visual_explain` calls so single-sentence stubs
  become full, clearly structured cards.
"""

from __future__ import annotations

import json
import re
import threading
from typing import Any, Callable, List, Optional

from core.opensky_hands.freeai_client import FreeAIClient
from ui_cards import ExplainCardSpec, get_explain_cards_overlay

_ACTION_PREFIX_RE = re.compile(
    r"^\s*(?:open|close|launch|start|stop|play|pause|resume|mute|unmute|click|"
    r"scroll|type|press|switch|focus|send|call|ring|set|turn|increase|decrease|"
    r"search|find|google|check|read|copy|paste|delete|shutdown|restart|quit|exit)\b",
    re.IGNORECASE,
)

_NON_VISUAL_RE = re.compile(
    r"\b(?:time|date|day|today|weather|temperature|forecast|battery|cpu|ram|disk|"
    r"wifi|bluetooth|volume|brightness|alarm|reminder|timer|calendar|email|mail|"
    r"whatsapp|message|chat|notification|music|song|spotify|youtube|video|tab|"
    r"window|camera|file|folder|screenshot|who\s+are\s+you|your\s+name|"
    r"how\s+are\s+you|hear\s+me|hello|hi|hey|thanks|thank\s+you)\b",
    re.IGNORECASE,
)

_EXPLAIN_TRIGGER_RE = re.compile(
    r"\b(?:explain|teach\s+me|walk\s+me\s+through|break\s+down|concept\s+of|"
    r"overview\s+of|meaning\s+of|for\s+\d+\s+marks?|difference\s+between|"
    r"compare|comparison|how\s+does\s+\S.+?\bwork|how\s+do\s+\S.+?\bwork|"
    r"why\s+does|solve|derive|prove|equation|formula|integral|derivative|"
    r"quadratic|pythagoras|show\s+(?:me\s+)?cards?|cards?\s+and\s+explain|"
    r"samjhao|kaise\s+kaam)\b",
    re.IGNORECASE,
)

_DECK_SYSTEM_PROMPT = (
    "Design a concise, high-clarity ASTRA-style visual card deck to accompany a spoken explanation.\n"
    "Return ONLY valid JSON: {\"cards\": [...]}.\n"
    "Choose the natural number of cards for the topic (1 for simple definition/equation, 2-4 for complex/detailed):\n"
    "- card: {\"kind\":\"card\", \"title\":\"short lowercase\", \"heading\":\"Bold Headline\", "
    "\"summary\":\"1-2 crisp sentences\", \"items\":[\"3 to 4 concise key bullets\"]}\n"
    "- math: {\"kind\":\"math\", \"title\":\"worked solution\", \"heading\":\"Equation / Proof\", "
    "\"steps\":[{\"tex\":\"E = mc^{2}\", \"note\":\"mass-energy equivalence\"}]} (use for equations, formulas, derivations, and step-by-step math!)\n"
    "- bars: {\"kind\":\"bars\", \"title\":\"numbers\", \"unit\":\"ms\", "
    "\"bars\":[{\"label\":\"Option A\", \"value\":120}]} (use for numeric comparisons & metrics!)\n"
    "- flow: {\"kind\":\"flow\", \"title\":\"process flow\", \"nodes\":[{\"id\":\"a\",\"label\":\"Step\","
    "\"shape\":\"round\"|\"step\"|\"diamond\"}], \"links\":[{\"from\":\"a\",\"to\":\"b\",\"label\":\"why\"}]}\n"
    "- draw: {\"kind\":\"draw\", \"title\":\"sketch\", \"heading\":\"Diagram\", "
    "\"shapes\":[{\"type\":\"circle\"|\"rect\"|\"arrow\"|\"line\"|\"text\", \"x\":500, \"y\":500, \"r\":200, \"label\":\"...\"}]} (0..1000 coords)\n"
    "- table: {\"kind\":\"table\", \"title\":\"comparison\", \"columns\":[\"Col1\",\"Col2\"], \"rows\":[[\"a\",\"b\"]]}\n"
    "- list: {\"kind\":\"list\", \"title\":\"key takeaways\", \"items\":[\"3 to 4 ordered takeaways\"]}\n"
    "Every card MUST be complete, informative, and tailored to the user's question and spoken context."
)


def should_auto_explain(user_text: str, spoken_opening: str = "") -> bool:
    """Return True only when the user asks for a substantive explanation/math/comparison."""
    clean = " ".join((user_text or "").split()).strip()
    if len(clean) < 6:
        return False
    if _ACTION_PREFIX_RE.match(clean):
        return False
    # Never auto-pop cards for status, utility, weather, time, or casual chat
    if _NON_VISUAL_RE.search(clean) and "explain" not in clean.lower() and "card" not in clean.lower():
        return False
    return bool(_EXPLAIN_TRIGGER_RE.search(clean))


def is_sparse_spec(spec: ExplainCardSpec) -> bool:
    """Detect tiny/minimal single-card stubs generated under live-audio token pressure."""
    if spec.kind in ("flow", "table", "draw", "math", "bars") and (
        spec.nodes or spec.rows or spec.shapes or spec.steps or spec.bars
    ):
        return False
    if len(spec.items) >= 2:
        return False
    return len(spec.summary) < 110


def _default_json_call(prompt: str) -> Optional[dict[str, Any]]:
    """Query `core.gemini.as_json` using the project's existing fast quota-aware ladder."""
    try:
        from core.gemini import FAST, as_json
        res = as_json(
            prompt,
            tier=FAST,
            config={"system_instruction": _DECK_SYSTEM_PROMPT, "temperature": 0.2},
            timeout_ms=12_000,
            default=None,
        )
        return res if isinstance(res, dict) else None
    except Exception:
        return None


def _strip_json(raw: str) -> Optional[dict[str, Any]]:
    text = (raw or "").strip()
    if "{" in text and "}" in text:
        text = text[text.find("{") : text.rfind("}") + 1]
    try:
        obj = json.loads(text)
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None


def build_cards_for_topic(
    user_text: str,
    spoken_context: str = "",
    *,
    json_fn: Optional[Callable[[str], Optional[dict[str, Any]]]] = None,
    freeai_client: Optional[FreeAIClient] = None,
) -> List[ExplainCardSpec]:
    """Generate 1-4 rich ASTRA ExplainCardSpecs tailored to `user_text` & `spoken_context`."""
    prompt = f"User request: {user_text.strip()}\n"
    if spoken_context.strip():
        prompt += f"Spoken explanation context so cards stay 100% synced: {spoken_context.strip()[:500]}\n"
    prompt += "Produce the JSON {\"cards\": [...]} now."

    caller = json_fn or _default_json_call
    parsed = caller(prompt)

    if not parsed:
        brain = freeai_client or FreeAIClient(timeout=12.0)
        if brain.is_configured:
            try:
                raw = brain.chat(
                    [
                        {"role": "system", "content": _DECK_SYSTEM_PROMPT},
                        {"role": "user", "content": prompt},
                    ],
                    temperature=0.2,
                )
                parsed = _strip_json(raw)
            except Exception:
                parsed = None

    if not parsed or not isinstance(parsed.get("cards"), list):
        return []

    specs: List[ExplainCardSpec] = []
    for raw_card in parsed["cards"][:4]:
        if not isinstance(raw_card, dict):
            continue
        spec = ExplainCardSpec.from_args(
            kind=raw_card.get("kind", "card"),
            title=raw_card.get("title", "explanation"),
            heading=raw_card.get("heading", ""),
            summary=raw_card.get("summary", ""),
            items=raw_card.get("items") or [],
            columns=raw_card.get("columns") or [],
            rows=raw_card.get("rows") or [],
            nodes=raw_card.get("nodes") or [],
            links=raw_card.get("links") or [],
            shapes=raw_card.get("shapes") or [],
            steps=raw_card.get("steps") or [],
            bars=raw_card.get("bars") or [],
            unit=raw_card.get("unit", ""),
            sources=raw_card.get("sources") or [],
            duration_sec=36.0,
            replace=False,
        )
        if spec.summary or spec.items or spec.rows or spec.nodes or spec.shapes or spec.steps or spec.bars:
            specs.append(spec)
    return specs


class VisualExplainCompanion:
    """Thread-safe background coordinator ensuring explanations always get visual cards."""

    def __init__(
        self,
        overlay_provider: Callable[[], Any] = get_explain_cards_overlay,
        card_builder: Callable[..., List[ExplainCardSpec]] = build_cards_for_topic,
    ) -> None:
        self._overlay_provider = overlay_provider
        self._card_builder = card_builder
        self._lock = threading.Lock()
        self._handled_turns: set[int] = set()
        self._superseded_turns: set[int] = set()
        self._shown_turns: set[int] = set()

    def mark_explicit_tool_call(self, turn_id: int) -> None:
        """Mark a turn as handled by an explicit `visual_explain` tool call."""
        with self._lock:
            self._superseded_turns.add(turn_id)
            self._handled_turns.add(turn_id)
            self._shown_turns.add(turn_id)

    def maybe_trigger_async(
        self,
        turn_id: int,
        user_text: str,
        spoken_opening: str = "",
    ) -> bool:
        """Trigger async card generation once per explanation turn when not superseded."""
        if not should_auto_explain(user_text, spoken_opening):
            return False
        with self._lock:
            if turn_id in self._handled_turns or turn_id in self._superseded_turns:
                return False
            self._handled_turns.add(turn_id)
            # Bound memory growth
            if len(self._handled_turns) > 64:
                self._handled_turns = {t for t in self._handled_turns if t >= turn_id - 16}

        th = threading.Thread(
            target=self._run_turn,
            args=(turn_id, user_text, spoken_opening),
            daemon=True,
            name=f"visual-companion-{turn_id}",
        )
        th.start()
        return True

    def _run_turn(self, turn_id: int, user_text: str, spoken_opening: str) -> None:
        specs = self._card_builder(user_text, spoken_opening)
        if not specs:
            return
        with self._lock:
            if turn_id in self._superseded_turns:
                return
            self._shown_turns.add(turn_id)
        overlay = self._overlay_provider()
        if overlay is None:
            return
        if len(specs) > 1 and hasattr(overlay, "show_cards"):
            overlay.show_cards(specs, stagger_ms=1900)
        else:
            for sp in specs:
                overlay.show_card(sp)

    def stream_response_if_unhandled(
        self,
        turn_id: int,
        spoken_so_far: str,
        title: str = "response",
    ) -> bool:
        """Stream spoken text on screen immediately as chunks arrive."""
        clean = " ".join((spoken_so_far or "").split()).strip()
        if not clean:
            return False
        with self._lock:
            if turn_id in self._superseded_turns:
                return False
        overlay = self._overlay_provider()
        if overlay is None:
            return False
        if hasattr(overlay, "stream_response"):
            overlay.stream_response(turn_id, clean, title or "response")
            return True
        return False

    def show_response_if_unhandled(
        self,
        turn_id: int,
        assistant_text: str,
        title: str = "response",
    ) -> bool:
        """Show the assistant's spoken text on screen when no visual deck was shown."""
        clean = " ".join((assistant_text or "").split()).strip()
        if not clean:
            return False
        with self._lock:
            if turn_id in self._shown_turns or turn_id in self._superseded_turns:
                return False
            self._shown_turns.add(turn_id)
            if len(self._shown_turns) > 64:
                self._shown_turns = {t for t in self._shown_turns if t >= turn_id - 16}
        overlay = self._overlay_provider()
        if overlay is None:
            return False
        if hasattr(overlay, "stream_response"):
            overlay.stream_response(turn_id, clean, title or "response")
            return True
        spec = ExplainCardSpec.from_args(
            kind="note",
            title=title or "response",
            summary=clean,
            duration_sec=18.0,
            replace=True,
        )
        overlay.show_card(spec)
        return True
