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
    "build_slack_adapter",
    "build_telegram_adapter",
    "build_webhook_adapter",
    "is_mentioned",
]
