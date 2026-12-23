"""What the settings page asks where the creatures run (``ui.node`` in kohaku.yaml)."""

from typing import Any

from kt_qqbot import hub as hub_registry


def gateways(engine: Any) -> dict[str, dict[str, str]]:
    """The name and gateway state of every bot that is open, by AppID."""
    return {
        app_id: {
            "name": hub.bot_identity.get("username", ""),
            "gateway": hub.status,
        }
        for app_id, hub in hub_registry.running_hubs().items()
    }


async def apply_credentials(engine: Any, *, app_id: str) -> None:
    """Let an open bot use its stored credentials, or stop when it has none now."""
    await hub_registry.apply_credentials(app_id)
