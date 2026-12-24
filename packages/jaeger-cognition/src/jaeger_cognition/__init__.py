"""jaeger-cognition: persistent world model, temporal awareness & 24/7 autonomous life loop."""

from .affect import AffectCue, analyze_assistant_affect, analyze_user_affect
from .autodream import AutoDreamEngine, SkillProbeProtocol, parse_heartbeat_agenda, validate_skill_proposal
from .capability_gap import (
    DEFAULT_MCP_CATALOG,
    PROPOSAL_TYPES,
    CapabilityGapDetector,
    CapabilityProposal,
    FailureRecord,
    GapEvidence,
)
from .characters import (
    AVATAR_EMOTIONS,
    AVATAR_GESTURES,
    AVATAR_MOVES,
    BUILTIN_SPECIALIST_AGENTS,
    CharacterCard,
    CharacterStore,
    SpecialistAgent,
    compile_layered_system_prompt,
    export_character_card_v3,
    parse_character_card_json,
    parse_character_card_png,
    slugify_character_id,
)
from .dossiers import GoalDossier, GoalDossierStore, parse_dossier_updates
from .identity import CharacterOverlay, IdentityProfile, IdentityStore
from .initiative import InitiativeEngine
from .life_loop import CognitiveLifeLoop, CognitiveState, ProactiveHandler
from .owner_model import OwnerModel
from .project_context import (
    INSTRUCTION_FILENAMES,
    ProjectInstructionFile,
    compile_project_context_block,
    discover_project_instructions,
)
from .recurring_workflow import (
    RecurringWorkflowMiner,
    RoutineProposal,
    SessionToolTrace,
    ToolCallEvent,
    infer_cron_schedule,
)
from .reflection import PostTaskReflector, ReflectionOutcome
from .routine_learning import RoutineLearningStore
from .spatial import SpatialWorldStore
from .synthesis import CognitiveGraphEngine
from .world_model import PerceptionEvent, WorldFact, WorldModelStore

__all__ = [
    "AVATAR_EMOTIONS",
    "AVATAR_GESTURES",
    "AVATAR_MOVES",
    "AffectCue",
    "AutoDreamEngine",
    "BUILTIN_SPECIALIST_AGENTS",
    "CapabilityGapDetector",
    "CapabilityProposal",
    "CharacterCard",
    "CharacterOverlay",
    "CharacterStore",
    "CognitiveGraphEngine",
    "CognitiveLifeLoop",
    "CognitiveState",
    "DEFAULT_MCP_CATALOG",
    "FailureRecord",
    "GapEvidence",
    "GoalDossier",
    "GoalDossierStore",
    "IdentityProfile",
    "IdentityStore",
    "INSTRUCTION_FILENAMES",
    "InitiativeEngine",
    "OwnerModel",
    "PROPOSAL_TYPES",
    "PerceptionEvent",
    "PostTaskReflector",
    "ProactiveHandler",
    "ProjectInstructionFile",
    "RecurringWorkflowMiner",
    "ReflectionOutcome",
    "RoutineLearningStore",
    "RoutineProposal",
    "SessionToolTrace",
    "SkillProbeProtocol",
    "SpatialWorldStore",
    "SpecialistAgent",
    "ToolCallEvent",
    "WorldFact",
    "WorldModelStore",
    "analyze_assistant_affect",
    "analyze_user_affect",
    "compile_layered_system_prompt",
    "compile_project_context_block",
    "discover_project_instructions",
    "export_character_card_v3",
    "infer_cron_schedule",
    "parse_character_card_json",
    "parse_character_card_png",
    "parse_dossier_updates",
    "parse_heartbeat_agenda",
    "slugify_character_id",
    "validate_skill_proposal",
]
