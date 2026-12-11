"""Teams HTML Widget envelope; chart data travels over authenticated invokes."""

import html
import json
import os
from pathlib import Path
from urllib.parse import urlsplit

from microsoft_agents.hosting.core import TurnContext

from contracts import ChartBundle

INVOKE_NAME = "htmlwidget/calltool"
MAX_WIDGETS = 32


class WidgetError(ValueError):
    pass


def sub_channel(context: TurnContext) -> str:
    """Microsoft 365 Copilot shares Teams' channel and is identified by its sub-channel."""
    activity = context.activity
    value = activity.channel_id.sub_channel if activity.channel_id else None
    if not value and isinstance(activity.channel_data, dict):
        value = activity.channel_data.get("productContext")
    return value.strip().lower() if isinstance(value, str) else ""


def enabled(context: TurnContext) -> bool:
    if not context.activity.channel_id or context.activity.channel_id.channel != "msteams":
        return False
    # Copilot doesn't render HTML Widgets; it keeps the Adaptive Card experience.
    if sub_channel(context) == "copilot":
        return False
    mode = (os.getenv("TEAMS_CHART_EXPERIENCE") or "html_widget").strip().lower()
    if mode not in {"html_widget", "adaptive_card"}:
        raise WidgetError("TEAMS_CHART_EXPERIENCE must be html_widget or adaptive_card.")
    return mode == "html_widget"


def require_teams(context: TurnContext) -> None:
    activity = context.activity
    if (
        context.identity is None or not context.identity.is_authenticated
        or not activity.channel_id or activity.channel_id.channel != "msteams"
        or activity.conversation is None or not tenant_id(context)
        or not activity.conversation.id or activity.recipient is None or not activity.recipient.id
    ):
        raise WidgetError("The chart widget requires an authenticated Teams conversation and tenant.")


def tenant_id(context: TurnContext) -> str:
    conversation = context.activity.conversation
    if conversation and conversation.tenant_id:
        return conversation.tenant_id
    data = context.activity.channel_data
    tenant = data.get("tenant") if isinstance(data, dict) else None
    value = tenant.get("id") if isinstance(tenant, dict) else None
    return value if isinstance(value, str) else ""


def markdown(widget_id: str) -> str:
    assets = os.getenv("TEAMS_WIDGET_ASSET_BASE_URL", "").strip().rstrip("/")
    parsed = urlsplit(assets)
    if (
        parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password
        or parsed.query or parsed.fragment or parsed.port not in (None, 443)
        or parsed.hostname in {"localhost", "127.0.0.1", "::1"}
    ):
        raise WidgetError(
            "Set TEAMS_WIDGET_ASSET_BASE_URL to the public HTTPS directory containing widget.js and widget.css, "
            "or set TEAMS_CHART_EXPERIENCE=adaptive_card."
        )
    document = Path(__file__).with_name("teams_widget.html").read_text(encoding="utf-8")
    document = document.replace("__ASSET_BASE__", html.escape(assets, quote=True))
    document = document.replace("__WIDGET_ID__", widget_id)
    payload = {
        "type": "widget/mcp-ui",
        "name": "Interactive charts",
        "description": "Explore chart values, filter categories and series, and drill into the data.",
        "domain": f"https://{parsed.netloc}",
        "correlationId": widget_id,
        "html": document,
        "securityPolicy": {
            "connectDomains": [],
            "resourceDomains": [f"https://{parsed.netloc}"],
            "frameDomains": [],
            "baseUriDomains": [],
        },
    }
    return "```html-widget\n" + json.dumps(payload, separators=(",", ":")) + "\n```"


def result(widget_id: str, bundle: ChartBundle, depth: int = 0) -> dict:
    return {
        "version": 1, "id": widget_id, "depth": depth,
        "chart": bundle.model_dump(exclude={"images", "adaptive_card", "adaptive_supported", "fallback_reason"}),
    }


def tool_response(data: dict | None = None, error: str | None = None) -> dict:
    return {
        "responseType": "htmlwidget/calltoolresult",
        "callToolResult": {
            "content": [{"type": "text", "text": error or "Chart ready."}],
            "structuredContent": data or {},
            "isError": error is not None,
        },
    }
