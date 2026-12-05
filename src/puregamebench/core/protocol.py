"""Core protocol types, constants, and puzzle hashing for PureGameBenchmark."""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
import hashlib
import json
import random
from typing import TYPE_CHECKING, Any, Literal, Protocol, runtime_checkable

if TYPE_CHECKING:
    from rich.console import RenderableType

Tier = Literal["easy", "medium", "hard"]

TIER_WEIGHTS: dict[Tier, int] = {
    "easy": 1,
    "medium": 2,
    "hard": 3,
}

DEFAULT_TIER_TIMEOUTS: dict[Tier, int] = {
    "easy": 600,
    "medium": 900,
    "hard": 1800,
}


class TerminalReason(StrEnum):
    """Canonical terminal reasons for a single level attempt."""

    SOLVED = "solved"
    OUT_OF_CALLS = "out_of_calls"
    OUT_OF_STEPS = "out_of_steps"
    OUT_OF_TIME = "out_of_time"
    OUT_OF_CHANCES = "out_of_chances"
    DEADLOCK = "deadlock"
    FAILED_FINAL_ATTEMPT = "failed_final_attempt"
    CONTEXT_OVERFLOW = "context_overflow"
    EMPTY_RESPONSE_LIMIT = "empty_response_limit"
    API_ERROR = "api_error"
    INTERRUPTED = "interrupted"


@dataclass
class LevelLimits:
    """Resource and budget limits for a single puzzle tier."""

    max_duration_sec: int
    max_tool_calls: int
    max_steps: int
    max_batch_size: int = 20
    max_chances: int = 1
    max_empty_retries: int = 3


@dataclass
class StepBudget:
    """Remaining budget passed into GameInstance.apply_tool_call."""

    remaining_steps: int
    remaining_calls: int
    max_batch_size: int


@dataclass
class StepOutcome:
    """Result returned by GameInstance.apply_tool_call for one tool call."""

    feedback: str
    steps_delta: int = 0
    valid: bool = True
    chance_reset: bool = False
    terminal: TerminalReason | None = None
    frames: list[dict[str, Any]] = field(default_factory=list)
    action_label: str = ""
    extra_metrics: dict[str, Any] = field(default_factory=dict)


@dataclass
class PuzzleSpec:
    """Self-contained puzzle specification stored in suites and passed to plugins.

    Convention: every game plugin MUST set a numeric (``int | float``)
    ``difficulty_metrics["primary"]`` key so ``verify_suite`` can check
    ``easy < medium < hard`` difficulty monotonicity uniformly across all games.
    """

    id: str
    game_id: str
    tier: Tier
    seed: int
    payload: dict[str, Any]
    witness: dict[str, Any]
    puzzle_hash: str
    difficulty_metrics: dict[str, Any]
    legacy_id: str | None = None


@dataclass
class VerifyResult:
    """Validation result returned by GamePlugin.verify_puzzle."""

    ok: bool
    errors: list[str] = field(default_factory=list)
    unique: bool | None = None


@dataclass
class GameMeta:
    """Static metadata describing a registered game plugin."""

    id: str
    name: str
    phase: int
    category: str
    version: str
    rules_version: str
    has_hidden_state: bool
    default_limits: dict[Tier, LevelLimits]


@runtime_checkable
class GameInstance(Protocol):
    """Stateful per-attempt game session protocol."""

    def system_prompt(self) -> str: ...

    def initial_message(self) -> str: ...

    def fixed_initial_context(self) -> bool:
        """Return True if initial_message() should stay pinned in the context header."""
        ...

    def tools(self) -> list[dict[str, Any]]: ...

    def apply_tool_call(
        self, name: str, arguments: dict[str, Any], budget: StepBudget
    ) -> StepOutcome: ...

    def render_ascii(self) -> str: ...

    def render_rich(self) -> RenderableType: ...

    def snapshot(self, reveal_secret: bool = False) -> dict[str, Any]: ...

    def public_secret_truth(self) -> dict[str, Any] | None: ...


@runtime_checkable
class GamePlugin(Protocol):
    """Game plugin factory and suite generator/verifier protocol."""

    meta: GameMeta

    def create_instance(self, puzzle: PuzzleSpec) -> GameInstance: ...

    def generate_puzzle(
        self,
        tier: Tier,
        rng: random.Random,
        index: int,
        deadline_mono: float | None = None,
    ) -> PuzzleSpec: ...

    def verify_puzzle(self, puzzle: PuzzleSpec) -> VerifyResult: ...


def compute_puzzle_hash(
    game_id: str, payload: dict[str, Any], rules_version: str
) -> str:
    """Compute canonical SHA-256 hex digest for (game_id, payload, rules_version)."""
    canonical = json.dumps(
        {
            "game_id": game_id,
            "payload": payload,
            "rules_version": rules_version,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
