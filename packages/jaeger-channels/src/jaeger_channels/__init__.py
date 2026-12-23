"""jaeger-channels: standalone multi-channel notification & messaging relay."""

from .adapters import (
    ChannelConfigError,
    ChannelConfigStore,
    ChannelIngressSupervisor,
    DiscordChannelPoller,
    MatrixChannelPoller,
    SlackChannelPoller,
    TelegramPoller,
    build_discord_adapter,
    build_imessage_adapter,
    build_matrix_adapter,
    build_slack_adapter,
    build_telegram_adapter,
)
from .discord_guard import AmbientMessage, AmbientRoomBuffer, BotLoopGuard, is_mentioned
from .optional_adapters import (
    OPTIONAL_CHANNEL_BY_ID,
    OPTIONAL_CHANNEL_IDS,
    OPTIONAL_CHANNEL_SPECS,
    OptionalChannelSpec,
    build_optional_channel_adapter,
    discover_optional_channels,
)
from .pairing import ApprovedSender, ChannelPairingStore, PAIRING_POLICIES, PairingConflict, PairingRequest
from .relay import ChannelHub, OutboxMessage, SUPPORTED_CHANNELS
from .webhook import WEBHOOK_TIMEOUT_S, WebhookConfigError, build_webhook_adapter

__all__ = [
    "AmbientMessage",
    "ApprovedSender",
    "AmbientRoomBuffer",
    "BotLoopGuard",
    "ChannelConfigError",
    "ChannelConfigStore",
    "ChannelHub",
    "ChannelPairingStore",
    "ChannelIngressSupervisor",
    "DiscordChannelPoller",
    "OPTIONAL_CHANNEL_BY_ID",
    "OPTIONAL_CHANNEL_IDS",
    "OPTIONAL_CHANNEL_SPECS",
    "OptionalChannelSpec",
    "OutboxMessage",
    "PAIRING_POLICIES",
    "PairingConflict",
    "PairingRequest",
    "SUPPORTED_CHANNELS",
    "MatrixChannelPoller",
    "SlackChannelPoller",
    "TelegramPoller",
    "WEBHOOK_TIMEOUT_S",
    "WebhookConfigError",
    "build_discord_adapter",
    "build_imessage_adapter",
    "build_matrix_adapter",
    "build_optional_channel_adapter",
    "build_slack_adapter",
    "build_telegram_adapter",
    "build_webhook_adapter",
    "discover_optional_channels",
    "is_mentioned",
]
