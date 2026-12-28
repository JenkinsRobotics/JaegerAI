"""jaeger-cognition: persistent world model, temporal awareness & 24/7 autonomous life loop."""

from .affect import AffectCue, analyze_assistant_affect, analyze_user_affect
from .autodream import (
    AutoDreamEngine,
    SkillProbeProtocol,
    parse_heartbeat_agenda,
    validate_skill_proposal,
)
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
from .learning_loop import (
    ClosedLearningLoop,
    LearningLoopOutcome,
    VerificationResult,
    default_independent_verifier,
    draft_skill_from_gap,
    sanitize_research_query,
)
from .learning_loop_model import (
    build_friction_gap_proposals,
    draft_skill_with_model,
    verify_skill_with_model,
)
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
from .vision_spatial_bridge import (
    BoundingBox2D,
    CameraIntrinsics,
    ProjectedDetection,
    VisionDetection,
    VisionSpatialBridge,
    decayed_confidence,
    estimate_range_from_bbox,
    project_detection_to_rep103,
)
from .world_model import PerceptionEvent, WorldFact, WorldModelStore

__all__ = [
    "AVATAR_EMOTIONS",
    "AVATAR_GESTURES",
    "AVATAR_MOVES",
    "BUILTIN_SPECIALIST_AGENTS",
    "DEFAULT_MCP_CATALOG",
    "INSTRUCTION_FILENAMES",
    "PROPOSAL_TYPES",
    "AffectCue",
    "AutoDreamEngine",
    "BoundingBox2D",
    "CameraIntrinsics",
    "CapabilityGapDetector",
    "CapabilityProposal",
    "CharacterCard",
    "CharacterOverlay",
    "CharacterStore",
    "ClosedLearningLoop",
    "CognitiveGraphEngine",
    "CognitiveLifeLoop",
    "CognitiveState",
    "FailureRecord",
    "GapEvidence",
    "GoalDossier",
    "GoalDossierStore",
    "IdentityProfile",
    "IdentityStore",
    "InitiativeEngine",
    "LearningLoopOutcome",
    "OwnerModel",
    "PerceptionEvent",
    "PostTaskReflector",
    "ProactiveHandler",
    "ProjectInstructionFile",
    "ProjectedDetection",
    "RecurringWorkflowMiner",
    "ReflectionOutcome",
    "RoutineLearningStore",
    "RoutineProposal",
    "SessionToolTrace",
    "SkillProbeProtocol",
    "SpatialWorldStore",
    "SpecialistAgent",
    "ToolCallEvent",
    "VerificationResult",
    "VisionDetection",
    "VisionSpatialBridge",
    "WorldFact",
    "WorldModelStore",
    "analyze_assistant_affect",
    "analyze_user_affect",
    "build_friction_gap_proposals",
    "compile_layered_system_prompt",
    "compile_project_context_block",
    "decayed_confidence",
    "default_independent_verifier",
    "discover_project_instructions",
    "draft_skill_from_gap",
    "draft_skill_with_model",
    "estimate_range_from_bbox",
    "export_character_card_v3",
    "infer_cron_schedule",
    "parse_character_card_json",
    "parse_character_card_png",
    "parse_dossier_updates",
    "parse_heartbeat_agenda",
    "project_detection_to_rep103",
    "sanitize_research_query",
    "slugify_character_id",
    "validate_skill_proposal",
    "verify_skill_with_model",
]
