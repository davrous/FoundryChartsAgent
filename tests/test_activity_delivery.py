import asyncio
import base64
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock

from aiohttp import ClientSession
import pytest
from agent_framework import Agent
from microsoft_agents.activity import Activity, Attachment, ResourceResponse, RoleTypes
from microsoft_agents.hosting.core import ChannelServiceAdapter, ConnectorClientBase, TurnContext, TurnState
from microsoft_agents.hosting.core.authorization import ClaimsIdentity
from microsoft_agents.hosting.core.channel_adapter import ChannelAdapter
from microsoft_agents.hosting.core.connector.client.connector_client import ConnectorClient
from microsoft_agents.hosting.core.storage import MemoryStorage

from activity_bridge import ActivityOptions, ActivityTurns, ERROR_TEXT, TIMEOUT_TEXT
from activity_delivery import ActivityDelivery, HANDOVER_TEXT, ProactiveSender, supports_streaming
from agent import CALLER
from contracts import ChartBundle, ChartRequest, FileChartRequest
from progress import PROGRESS, report_progress
import teams_widget as widgets


async def turn(conversation="conversation", *, channel="emulator", mode="normal", text="Chart please",
               storage=None, role=None, channel_data=None, anonymous=False):
    sent = []

    async def send(context, activities):
        # Like ChannelServiceAdapter, expectReplies buffers instead of sending.
        if context.activity.delivery_mode == "expectReplies":
            context.buffered_reply_activities.extend(activities)
            return [ResourceResponse() for _ in activities]
        sent.extend(activities)
        return [ResourceResponse(id=f"response-{len(sent)}") for _ in activities]

    adapter = Mock(spec=ChannelServiceAdapter)
    adapter.send_activities = AsyncMock(side_effect=send)
    identity = ClaimsIdentity({}, "Anonymous") if anonymous else ClaimsIdentity(
        {"ver": "1.0", "aud": "recipient-app", "appid": "calling-app"}, "JWT"
    )
    context = TurnContext(adapter, Activity(
        type="message", id=f"input-{text}", text=text, channel_id=channel,
        delivery_mode=mode, service_url="https://connector.example.invalid",
        conversation={"id": conversation, "tenantId": "tenant"},
        from_property={"id": "user"}, recipient={"id": "bot", "role": role},
        channel_data=channel_data,
    ), identity)
    client = Mock(spec=ConnectorClient)
    client.conversations = SimpleNamespace(send_to_conversation=AsyncMock())
    client.close = AsyncMock()
    client.client = MagicMock(spec=ClientSession)
    response = AsyncMock()
    response.status = 201
    response.text.return_value = '{"id":"thread-response"}'
    client.client.post.return_value.__aenter__.return_value = response

    async def continue_conversation(claims, continuation, callback, audience=None):
        # Mirrors the SDK proactive turn: fresh services, closed after the callback.
        proactive_context = TurnContext(adapter, continuation, claims)
        proactive_context.services.set(ConnectorClientBase, client)
        try:
            await callback(proactive_context)
        finally:
            await client.close()

    adapter.continue_conversation_with_claims = AsyncMock(side_effect=continue_conversation)
    context.turn_state[ChannelAdapter.OAUTH_SCOPE_KEY] = "app://calling-app"
    state = TurnState()
    await state.load(context, storage if storage is not None else MemoryStorage())
    return context, state, sent, adapter.continue_conversation_with_claims, client


def add_chart():
    caller = CALLER.get()
    assert caller is not None
    caller.bundles.append(ChartBundle(
        id="chart", request=ChartRequest(), title="Chart", summary="Summary", rows=[],
        vega_lite={}, images={"png": "https://example.invalid/chart.png"},
        adaptive_card={"type": "AdaptiveCard", "version": "1.5", "body": [
            {"type": "Image", "url": "https://example.invalid/chart.png"},
        ]}, adaptive_supported=False, fallback_reason="Image fallback",
    ))


def runner(run, *, handoff=0.02, timeout=1):
    agent = Mock(spec=Agent)
    agent.run = AsyncMock(side_effect=run)
    return ActivityTurns(agent, ActivityOptions(
        proactive_after=handoff, heartbeat_seconds=0.01, turn_timeout=timeout,
    ))


async def drain(turns):
    await asyncio.wait_for(asyncio.gather(*list(turns.tasks)), timeout=2)


def widget_id(sent):
    envelope = next(a.text for a in sent if a.text and a.text.startswith("```html-widget\n"))
    return json.loads(envelope.split("\n")[1])["correlationId"]


async def widget_invoke(turns, context, state, sent, widget, name="load_chart", **arguments):
    context.activity.type = "invoke"
    context.activity.name = widgets.INVOKE_NAME
    context.activity.value = {"name": name, "arguments": {"id": widget, **arguments}}
    await turns.handle_widget(context, state)
    return sent[-1].value["body"]["callToolResult"]


@pytest.mark.parametrize("experience,channel,uses_widget", [
    (None, "msteams", True), ("", "msteams", True),
    ("html_widget", "msteams", True), ("adaptive_card", "msteams", False),
    ("html_widget", "emulator", False), ("html_widget", "msteams:COPILOT", False),
])
async def test_widget_default_flag_and_other_channels(monkeypatch, experience, channel, uses_widget):
    monkeypatch.delenv("TEAMS_CHART_EXPERIENCE", raising=False)
    if experience is not None:
        monkeypatch.setenv("TEAMS_CHART_EXPERIENCE", experience)
    monkeypatch.setenv("TEAMS_WIDGET_ASSET_BASE_URL", "https://assets.example.invalid/teams-widget/v1")

    async def run(messages):
        add_chart()
        add_chart()
        return SimpleNamespace(text="Two charts")

    context, state, sent, *_ = await turn(channel=channel, role=RoleTypes.agentic_identity)
    turns = runner(run)
    try:
        await turns.handle(context, state)
        if uses_widget:
            messages = [a for a in sent if a.text and a.text.startswith("```html-widget\n")]
            assert len(messages) == 2
            assert not any(a.attachments for a in sent)
            assert all(a.type == "message" and not a.entities for a in messages)
            envelope = json.loads(messages[0].text.split("\n")[1])
            assert envelope["type"] == "widget/mcp-ui"
            assert envelope["securityPolicy"]["connectDomains"] == []
            assert "https://assets.example.invalid/teams-widget/v1/widget.js" in envelope["html"]
            assert "chart.png" not in messages[0].text
            assert len(turns._conversation(context).widgets) == 2
        else:
            assert len(sent[-1].attachments) == 2
            assert not any(a.text and "html-widget" in a.text for a in sent)
    finally:
        await turns.close()


@pytest.mark.parametrize("product_context,uses_widget", [("COPILOT", False), ("TEAMS", True)])
async def test_widget_disabled_for_copilot_product_context(monkeypatch, product_context, uses_widget):
    monkeypatch.delenv("TEAMS_CHART_EXPERIENCE", raising=False)
    context, *_ = await turn(channel="msteams")
    context.activity.channel_data = {"productContext": product_context}
    assert widgets.enabled(context) is uses_widget


@pytest.mark.parametrize("assets", ["", "http://assets.example.invalid", "https://localhost/assets"])
async def test_widget_missing_or_invalid_assets_is_explicit(monkeypatch, assets):
    monkeypatch.setenv("TEAMS_WIDGET_ASSET_BASE_URL", assets)
    monkeypatch.setenv("TEAMS_CHART_EXPERIENCE", "html_widget")

    async def run(messages):
        add_chart()
        return SimpleNamespace(text="Summary")

    context, state, sent, *_ = await turn(channel="msteams", role=RoleTypes.agentic_identity)
    turns = runner(run)
    try:
        await turns.handle(context, state)
        assert "TEAMS_WIDGET_ASSET_BASE_URL" in sent[-1].text
        assert not turns._conversation(context).widgets
    finally:
        await turns.close()


async def test_widgets_load_and_drill_without_a_model_and_keep_followup_history(monkeypatch):
    from agent import ChartOutputMiddleware
    from chart_service import ChartService
    from test_protocols import bundle

    monkeypatch.setenv("TEAMS_WIDGET_ASSET_BASE_URL", "https://assets.example.invalid/v1")
    monkeypatch.setenv("TEAMS_CHART_EXPERIENCE", "html_widget")
    service = Mock(spec=ChartService)
    service.create = AsyncMock(side_effect=lambda request: bundle(request))
    middleware = ChartOutputMiddleware(service)

    async def run(messages):
        context = SimpleNamespace(stream=False, result=None)
        await middleware.process(context, AsyncMock(side_effect=AssertionError("No model call")))
        return SimpleNamespace(text=context.result.text)

    context, state, sent, *_ = await turn(channel="msteams", role=RoleTypes.agentic_identity)
    context.activity.value = {"action": "drill", "request": ChartRequest().model_dump()}
    turns = runner(run)
    try:
        await turns.handle(context, state)
        widget = widget_id(sent)
        loaded = await widget_invoke(turns, context, state, sent, widget)
        assert not loaded["isError"]
        assert loaded["structuredContent"]["id"] == widget
        assert "images" not in loaded["structuredContent"]["chart"]
        request = ChartRequest(title="Europe countries", query={"group_by": "country", "filters": {"region": ["Europe"]}})
        drilled = await widget_invoke(turns, context, state, sent, widget, "drill_chart", request=request.model_dump())
        assert not drilled["isError"]
        assert drilled["structuredContent"]["chart"]["request"] == request.model_dump()
        assert service.create.await_count == 2
        assert "Europe countries" in state.conversation.get_value("chart_history")[-1]["text"]
        loaded_again = await widget_invoke(turns, context, state, sent, widget)
        assert loaded_again["structuredContent"] == drilled["structuredContent"]
        assert drilled["structuredContent"]["depth"] == 1
        back = await widget_invoke(turns, context, state, sent, widget, "back_chart")
        assert not back["isError"]
        assert back["structuredContent"] == loaded["structuredContent"]
        assert back["structuredContent"]["depth"] == 0
        assert service.create.await_count == 2
        assert state.conversation.get_value("chart_history")[-2]["text"] == "Go back to the previous chart."
        top = await widget_invoke(turns, context, state, sent, widget, "back_chart")
        assert top["isError"] and "top level" in top["content"][0]["text"]
    finally:
        await turns.close()


@pytest.mark.parametrize("change", ["conversation", "tenant", "bot", "thread", "anonymous", "clear", "unknown", "invalid"])
async def test_widget_invokes_are_scoped_and_invalidated(monkeypatch, change):
    monkeypatch.setenv("TEAMS_CHART_EXPERIENCE", "html_widget")
    monkeypatch.setenv("TEAMS_WIDGET_ASSET_BASE_URL", "https://assets.example.invalid/v1")

    async def run(messages):
        add_chart()
        return SimpleNamespace(text="Summary")

    context, state, sent, *_ = await turn(channel="msteams", role=RoleTypes.agentic_identity)
    if change == "thread":
        context.activity.channel_data = thread_data("A")
    turns = runner(run)
    try:
        await turns.handle(context, state)
        widget = next(iter(turns._conversation(context).widgets))
        if change == "conversation":
            context.activity.conversation.id = "other"
        elif change == "tenant":
            context.activity.conversation.tenant_id = "other"
        elif change == "bot":
            context.activity.recipient.id = "other"
        elif change == "thread":
            context.activity.channel_data = thread_data("B")
        elif change == "anonymous":
            context.identity.claims.clear()
            context.identity.authentication_type = "Anonymous"
        elif change == "clear":
            context.activity.text = "/clear"
            await turns.handle(context, state)
        name = "execute_code" if change == "unknown" else "drill_chart"
        result = await widget_invoke(turns, context, state, sent, widget, name, request={"kind": "execute_code"})
        assert result["isError"] and result["content"][0]["text"]
        assert turns.agent.run.await_count == 1
    finally:
        await turns.close()


async def test_widget_clear_during_drill_discards_late_result(monkeypatch):
    monkeypatch.setenv("TEAMS_CHART_EXPERIENCE", "html_widget")
    started, release = asyncio.Event(), asyncio.Event()

    async def run(messages):
        started.set()
        await release.wait()
        add_chart()
        return SimpleNamespace(text="Late result")

    context, state, sent, *_ = await turn(channel="msteams", role=RoleTypes.agentic_identity)
    turns = runner(run)
    add_token = CALLER.set(SimpleNamespace(bundles=[]))
    try:
        add_chart()
        turns._conversation(context).widgets["widget"] = CALLER.get().bundles[0]
    finally:
        CALLER.reset(add_token)
    request = asyncio.create_task(widget_invoke(
        turns, context, state, sent, "widget", "drill_chart", request=ChartRequest().model_dump(),
    ))
    try:
        await started.wait()
        clear_context, clear_state, *_ = await turn(channel="msteams", text="/clear")
        clear = asyncio.create_task(turns.handle(clear_context, clear_state))
        await asyncio.sleep(0)
        release.set()
        result = await request
        await clear
        assert result["isError"] and "cleared" in result["content"][0]["text"]
        assert not turns._conversation(context).widgets
    finally:
        release.set()
        await turns.close()


@pytest.mark.parametrize("detached", [False, True])
async def test_widget_envelopes_are_complete_messages_after_final(detached):
    context, _, sent, _, client = await turn(channel="msteams")
    delivery = ActivityDelivery(context)
    if detached:
        assert await delivery.detach()
    await delivery.finish("Summary", [], ["```html-widget\n{}\n```"])
    messages = [call.args[1] for call in client.conversations.send_to_conversation.await_args_list] if detached else sent[-2:]
    assert [a.text for a in messages] == ["Summary", "```html-widget\n{}\n```"]
    assert messages[-1].type == "message" and not messages[-1].entities
    assert messages[-1].text_format == "extendedmarkdown"


async def test_widget_invoke_uses_conversation_binding_not_unreliable_sender(monkeypatch):
    monkeypatch.setenv("TEAMS_CHART_EXPERIENCE", "html_widget")
    context, state, sent, *_ = await turn(channel="msteams")
    turns = runner(AsyncMock())
    caller = SimpleNamespace(bundles=[])
    token = CALLER.set(caller)
    try:
        add_chart()
    finally:
        CALLER.reset(token)
    try:
        turns._conversation(context).widgets["widget"] = caller.bundles[0]
        context.activity.from_property = None
        context.activity.service_url = "https://pilot.example.invalid/amer/"
        context.activity.conversation.tenant_id = None
        context.activity.channel_data = {"tenant": {"id": "tenant"}}
        result = await widget_invoke(
            turns, context, state, sent, "widget", __msteams__={"correlationId": "widget"},
        )
        assert not result["isError"]
        assert len(turns.conversations) == 1
        turns.agent.run.assert_not_awaited()
    finally:
        await turns.close()


async def test_widget_uploaded_chart_loads_but_never_drills_into_mock_sales(monkeypatch):
    monkeypatch.setenv("TEAMS_CHART_EXPERIENCE", "html_widget")
    context, state, sent, *_ = await turn(channel="msteams")
    turns = runner(AsyncMock())
    caller = SimpleNamespace(bundles=[])
    token = CALLER.set(caller)
    try:
        add_chart()
    finally:
        CALLER.reset(token)
    chart = caller.bundles[0]
    chart.request = FileChartRequest(query={"metric": "amount", "group_by": "department"})
    turns._conversation(context).widgets["widget"] = chart
    try:
        loaded = await widget_invoke(turns, context, state, sent, "widget")
        assert loaded["structuredContent"]["chart"]["request"]["source"] == "file"
        rejected = await widget_invoke(
            turns, context, state, sent, "widget", "drill_chart", request=ChartRequest().model_dump(),
        )
        assert rejected["isError"] and "uploaded columns" in rejected["content"][0]["text"]
        turns.agent.run.assert_not_awaited()
        assert state.conversation.get_value("chart_history") is None
    finally:
        await turns.close()


async def test_widget_reloads_and_drills_after_restart_from_persisted_state(monkeypatch):
    from activity_bridge import WIDGETS_KEY
    from agent import ChartOutputMiddleware
    from chart_service import ChartService
    from test_protocols import bundle

    monkeypatch.setenv("TEAMS_WIDGET_ASSET_BASE_URL", "https://assets.example.invalid/v1")
    monkeypatch.setenv("TEAMS_CHART_EXPERIENCE", "html_widget")
    service = Mock(spec=ChartService)
    service.create = AsyncMock(side_effect=lambda request: bundle(request))
    middleware = ChartOutputMiddleware(service)

    async def run(messages):
        context = SimpleNamespace(stream=False, result=None)
        await middleware.process(context, AsyncMock(side_effect=AssertionError("No model call")))
        return SimpleNamespace(text=context.result.text)

    # Stands in for the durable store the Activity host provides (FoundryStorage when hosted).
    storage = MemoryStorage()
    context, state, sent, *_ = await turn(
        channel="msteams", role=RoleTypes.agentic_identity, storage=storage,
    )
    context.activity.value = {"action": "drill", "request": ChartRequest().model_dump()}
    turns = runner(run)
    try:
        await turns.handle(context, state)
        widget = widget_id(sent)
        original = await widget_invoke(turns, context, state, sent, widget)
    finally:
        await turns.close()
    assert "test.png" not in json.dumps(storage._memory, default=str)

    # A resumed session has an empty process cache but the same persisted state.
    turns = runner(run)
    try:
        context, state, sent, *_ = await turn(
            channel="msteams", role=RoleTypes.agentic_identity, storage=storage,
        )
        context.activity.from_property = None
        context.activity.service_url = "https://pilot.example.invalid/emea/"
        reloaded = await widget_invoke(turns, context, state, sent, widget)
        assert not reloaded["isError"]
        assert reloaded["structuredContent"] == original["structuredContent"]
        request = ChartRequest(title="Europe countries", query={"group_by": "country", "filters": {"region": ["Europe"]}})
        drilled = await widget_invoke(turns, context, state, sent, widget, "drill_chart", request=request.model_dump())
        assert not drilled["isError"]
        history = state.conversation.get_value("chart_history")
        assert len(history) == 4 and "Europe countries" in history[-1]["text"]

        context, state, sent, *_ = await turn(
            channel="msteams", role=RoleTypes.agentic_identity, storage=storage,
        )
        reloaded = await widget_invoke(turns, context, state, sent, widget)
        assert reloaded["structuredContent"]["chart"]["request"] == request.model_dump()
        assert reloaded["structuredContent"]["depth"] == 1

        # Back also works after another restart, from the persisted navigation trail.
        turns_after_drill = runner(run)
        try:
            context, state, sent, *_ = await turn(
                channel="msteams", role=RoleTypes.agentic_identity, storage=storage,
            )
            back = await widget_invoke(turns_after_drill, context, state, sent, widget, "back_chart")
            assert not back["isError"]
            assert back["structuredContent"] == original["structuredContent"]
        finally:
            await turns_after_drill.close()
        context, state, sent, *_ = await turn(
            channel="msteams", role=RoleTypes.agentic_identity, storage=storage,
        )
        assert (await widget_invoke(turns, context, state, sent, widget))["structuredContent"]["depth"] == 0

        context, state, sent, *_ = await turn(
            channel="msteams", role=RoleTypes.agentic_identity, text="/clear", storage=storage,
        )
        await turns.handle(context, state)
        assert state.conversation.get_value(WIDGETS_KEY) == []
        context, state, sent, *_ = await turn(
            channel="msteams", role=RoleTypes.agentic_identity, storage=storage,
        )
        cleared = await widget_invoke(turns, context, state, sent, widget)
        assert cleared["isError"] and "cleared" in cleared["content"][0]["text"]
    finally:
        await turns.close()


async def test_uploaded_widget_charts_are_not_persisted(monkeypatch):
    from activity_bridge import WIDGETS_KEY

    monkeypatch.setenv("TEAMS_WIDGET_ASSET_BASE_URL", "https://assets.example.invalid/v1")
    monkeypatch.setenv("TEAMS_CHART_EXPERIENCE", "html_widget")

    async def run(messages):
        add_chart()
        CALLER.get().bundles[-1].request = FileChartRequest(query={"metric": "amount", "group_by": "department"})
        return SimpleNamespace(text="Summary")

    context, state, sent, *_ = await turn(channel="msteams", role=RoleTypes.agentic_identity)
    turns = runner(run)
    try:
        await turns.handle(context, state)
        assert turns._conversation(context).widgets
        assert state.conversation.get_value(WIDGETS_KEY) == []
    finally:
        await turns.close()

@pytest.mark.parametrize("channel,mode,role,expected", [
    ("msteams", "normal", None, True),
    ("msteams", "normal", RoleTypes.agentic_identity, False),
    ("msteams", "normal", RoleTypes.agentic_user, False),
    ("webchat", "normal", None, True),
    ("directline", "normal", None, True),
    ("test", "stream", None, True),
    ("emulator", "normal", None, False),
    ("msteams", "expectReplies", None, False),
])
async def test_streaming_matches_sdk_channel_capabilities(channel, mode, role, expected):
    context, *_ = await turn(channel=channel, mode=mode, role=role)
    assert supports_streaming(context) is expected


@pytest.mark.parametrize("channel,mode", [
    ("msteams", "normal"), ("webchat", "normal"), ("directline", "normal"), ("test", "stream"),
])
async def test_real_sdk_stream_delivers_content_before_final_with_all_cards(channel, mode):
    context, _, sent, _, _ = await turn(channel=channel, mode=mode)
    delivery = ActivityDelivery(context)
    cards = [Attachment(content_type="application/vnd.microsoft.card.adaptive", content={"type": "AdaptiveCard"})
             for _ in range(2)]
    await delivery.status("Querying data...")
    await delivery.status("Rendering chart...")
    await delivery.finish("Here are both charts.", cards)
    assert [a.type for a in sent] == ["typing", "typing", "typing", "message"]
    infos = [next(e for e in a.entities if e.type == "streaminfo") for a in sent]
    assert [e.stream_type for e in infos] == ["informative", "informative", "streaming", "final"]
    # Agents SDK 1.11 sends the final message without a stream sequence.
    assert [e.stream_sequence for e in infos] == [1, 2, 3, None]
    stream_id = infos[0].stream_id or "response-1"
    assert all(e.stream_id == stream_id for e in infos[1:])
    assert sent[-2].text == sent[-1].text
    assert sent[-1].text == "Here are both charts."
    assert sent[-1].attachments == cards
    assert all(not a.attachments for a in sent[:-1])
    with pytest.raises(RuntimeError, match="already"):
        await delivery.finish("Duplicate", cards)


async def test_stream_finalization_waits_for_content_transport_to_complete():
    context, _, sent, _, _ = await turn(mode="stream")
    delivery = ActivityDelivery(context)
    await delivery.status("Rendering chart...")
    content_started, acknowledge = asyncio.Event(), asyncio.Event()
    send = context.adapter.send_activities.side_effect

    async def delayed_send(context, activities):
        if any(e.type == "streaminfo" and e.stream_type == "streaming"
               for a in activities for e in a.entities or []):
            content_started.set()
            await acknowledge.wait()
        return await send(context, activities)

    context.adapter.send_activities.side_effect = delayed_send
    card = Attachment(content_type="application/vnd.microsoft.card.adaptive", content={"type": "AdaptiveCard"})
    final = asyncio.create_task(delivery.finish("Summary", [card]))
    try:
        await asyncio.wait_for(content_started.wait(), timeout=1)
        assert not final.done()
        assert not delivery.stream_context.final_sent
        assert all(a.type == "typing" and not a.attachments for a in sent)
        acknowledge.set()
        await asyncio.wait_for(final, timeout=1)
        assert [e.stream_type for a in sent for e in a.entities if e.type == "streaminfo"] == [
            "informative", "streaming", "final",
        ]
        assert sent[-1].attachments == [card]
    finally:
        acknowledge.set()
        if not final.done():
            final.cancel()
        await asyncio.gather(final, return_exceptions=True)


async def test_non_streaming_progress_and_combined_final():
    context, _, sent, _, _ = await turn()
    delivery = ActivityDelivery(context)
    await delivery.status("Querying data...")
    card = Attachment(content_type="application/vnd.microsoft.card.adaptive", content={})
    await delivery.finish("Summary", [card])
    assert sent[0].text == "Querying data..."
    assert sent[0].input_hint == "ignoringInput"
    assert sent[-1].text == "Summary" and sent[-1].attachments == [card]


def thread_data(root="root/1", *, channel=False):
    return {
        "replyChain": {"id": root},
        "channel" if channel else "chat": {"id": "19:containing@thread"},
    }


@pytest.mark.parametrize("detached", [False, True])
@pytest.mark.parametrize("role", [None, RoleTypes.agentic_identity])
@pytest.mark.parametrize("conversation_type", ["personal", "groupChat", "channel"])
async def test_threaded_delivery_routes_stream_cards_widgets_and_handoff(detached, role, conversation_type):
    context, _, sent, proactive, client = await turn(
        channel="msteams", role=role, channel_data=thread_data(channel=conversation_type == "channel"),
    )
    context.activity.conversation.conversation_type = conversation_type
    context.activity.service_url = "https://connector.example.invalid/amer/tenant/"
    delivery = ActivityDelivery(context)
    card = Attachment(content_type="application/vnd.microsoft.card.adaptive", content={})
    await delivery.status("Working")
    if detached:
        assert await delivery.detach()
    await delivery.finish("Summary", [card], ["```html-widget\n{}\n```"])
    posts = client.client.post.call_args_list
    assert posts
    assert all(call.args[0] == "v3/conversations/19%3Acontaining%40thread/replyChains/root%2F1"
               for call in posts)
    bodies = [call.kwargs["json"] for call in posts]
    assert bodies[-1]["text"] == "```html-widget\n{}\n```"
    assert bodies[-1]["textFormat"] == "extendedmarkdown"
    if role is None:
        assert bodies[0]["entities"][0]["streamType"] == "informative"
        # Only the first stream chunk selects the reply chain.
        finals = [call.args[1] for call in client.conversations.send_to_conversation.await_args_list]
        assert finals[-1].text == (HANDOVER_TEXT if detached else "Summary")
        assert all(call.args[0] == "conversation"
                   for call in client.conversations.send_to_conversation.await_args_list)
    else:
        assert bodies[0]["text"] == "Working"
    assert not sent
    assert any(body.get("attachments") for body in bodies) or (
        not detached and role is None and finals[-1].attachments == [card]
    )
    assert all(call.args[1].service_url == context.activity.service_url
               for call in proactive.await_args_list)


@pytest.mark.parametrize("failure", ["network", "http"])
async def test_thread_route_failure_never_falls_back_to_main_chat(failure):
    context, _, sent, _, client = await turn(
        channel="msteams", role=RoleTypes.agentic_identity, channel_data=thread_data(),
    )
    if failure == "network":
        client.client.post.side_effect = ConnectionError("Thread unavailable")
    else:
        response = client.client.post.return_value.__aenter__.return_value
        response.status = 404
        response.raise_for_status = Mock(side_effect=ConnectionError("Thread not found"))
    delivery = ActivityDelivery(context)
    with pytest.raises(ConnectionError):
        await delivery.finish("Summary", [])
    assert not sent
    client.conversations.send_to_conversation.assert_not_awaited()
    client.close.assert_awaited_once()


@pytest.mark.parametrize("data", [
    None, {"chat": {"id": "chat"}}, {"replyChain": {"id": "root"}},
    {"chat": {"id": "chat"}, "replyChain": {"id": None}},
])
async def test_missing_thread_metadata_keeps_existing_delivery(data):
    context, _, sent, proactive, _ = await turn(
        channel="msteams", role=RoleTypes.agentic_identity, channel_data=data,
    )
    await ActivityDelivery(context).finish("Summary", [])
    assert sent[-1].text == "Summary"
    proactive.assert_not_awaited()


@pytest.mark.parametrize("channel,conversation_type,added,welcomed", [
    ("msteams", "personal", "bot", True),
    ("webchat", None, "bot", True),
    ("msteams", "personal", "user", False),
    ("msteams", "channel", "bot", False),
    ("msteams:COPILOT", "personal", "bot", False),
])
async def test_welcome_only_when_the_agent_joins_a_personal_chat(channel, conversation_type, added, welcomed):
    from microsoft_agents.activity import ChannelAccount

    from activity_bridge import WELCOME_TEXT

    context, state, sent, *_ = await turn(channel=channel)
    context.activity.type = "conversationUpdate"
    context.activity.conversation.conversation_type = conversation_type
    context.activity.members_added = [ChannelAccount(id=added)]
    await runner(AsyncMock()).welcome(context, state)
    assert [activity.text for activity in sent] == ([WELCOME_TEXT] if welcomed else [])


@pytest.mark.parametrize("reset", ["/clear", "/foundry_new_preview"])
async def test_thread_histories_and_clear_are_isolated(monkeypatch, reset):
    monkeypatch.setenv("TEAMS_CHART_EXPERIENCE", "adaptive_card")
    seen = []

    async def run(messages):
        seen.append((CALLER.get().table, [message.text for message in messages]))
        return SimpleNamespace(text="Summary")

    storage = MemoryStorage()
    turns = runner(run, handoff=0.5)
    try:
        legacy_context, legacy_state, *_ = await turn(storage=storage, channel="msteams")
        legacy_state.conversation.set_value("chart_history", [{"role": "user", "text": "Legacy main chat"}])
        await legacy_state.save(legacy_context, force=True)
        for root, text in [("A", "First A"), ("B", "First B"), ("A", "Follow A"), ("A", reset),
                           ("B", "Follow B"), ("A", "Fresh A")]:
            context, state, _, _, client = await turn(
                channel="msteams", role=RoleTypes.agentic_identity,
                text=text, storage=storage, channel_data=thread_data(root),
            )
            if text == "Follow A":
                context.activity.conversation.id = "another-opaque-conversation"
            await turns.handle(context, state)
            if text == reset:
                assert "this thread's" in client.client.post.call_args.kwargs["json"]["text"]
        assert [messages for _, messages in seen] == [
            ["First A"], ["First B"], ["First A", "Summary\n", "Follow A"],
            ["First B", "Summary\n", "Follow B"], ["Fresh A"],
        ]
        await turns.close()
        turns = runner(run, handoff=0.5)
        context, state, *_ = await turn(
            channel="msteams", role=RoleTypes.agentic_identity, text="Reload B",
            storage=storage, channel_data=thread_data("B"),
        )
        await turns.handle(context, state)
        assert seen[-1][1] == ["First B", "Summary\n", "Follow B", "Summary\n", "Reload B"]
    finally:
        await turns.close()


async def test_push_uses_sdk_proactive_turn_with_original_identity_and_no_reply_to():
    context, _, sent, proactive, client = await turn()
    sender = ProactiveSender.capture(context)
    assert sender is not None
    activity = Activity(type="message", text="Done")
    await sender.send(activity)
    proactive.assert_awaited_once()
    identity, continuation, _, audience = proactive.await_args.args
    assert identity is context.identity and audience == "app://calling-app"
    assert continuation.conversation.id == "conversation"
    assert continuation.service_url == context.activity.service_url
    client.conversations.send_to_conversation.assert_awaited_once_with("conversation", activity)
    client.close.assert_awaited_once()
    assert activity.conversation.id == "conversation"
    assert activity.recipient.id == "user" and activity.from_property.id == "bot"
    assert activity.reply_to_id is None and activity.id is None
    assert not sent


async def test_anonymous_turn_has_no_proactive_sender():
    # The Agents SDK does not implement anonymous proactive delivery.
    context, *_ = await turn(anonymous=True)
    assert ProactiveSender.capture(context) is None


async def test_short_turn_does_not_push_and_persists_history():
    async def run(messages):
        add_chart()
        await report_progress("Rendering chart...")
        return SimpleNamespace(text="Summary")

    context, state, sent, proactive, _ = await turn()
    turns = runner(run, handoff=0.5)
    await turns.handle(context, state)
    assert sent[-1].text == "Summary" and len(sent[-1].attachments) == 1
    proactive.assert_not_awaited()
    assert len(state.conversation.get_value("chart_history")) == 2
    assert CALLER.get() is None and PROGRESS.get() is None
    await turns.close()


async def test_long_turn_returns_handoff_then_pushes_once_and_saves_after_http_return():
    release = asyncio.Event()
    storage = MemoryStorage()

    async def run(messages):
        await release.wait()
        await report_progress("Rendering chart...")
        add_chart()
        return SimpleNamespace(text="Final summary")

    context, state, sent, proactive, client = await turn(storage=storage)
    turns = runner(run)
    try:
        await turns.handle(context, state)
        assert sent[-1].text == HANDOVER_TEXT and not sent[-1].attachments
        assert not client.conversations.send_to_conversation.called
        count = len(sent)
        await state.save(context)  # The inbound application saves before the worker finishes.
        context.adapter.send_activities.side_effect = AssertionError("Inbound connector is closed")
        release.set()
        await drain(turns)
        assert len(sent) == count
        pushed = client.conversations.send_to_conversation.call_args.args[1]
        assert pushed.text == "Final summary" and len(pushed.attachments) == 1
        assert proactive.await_count == 1
        _, reloaded, *_ = await turn(storage=storage)
        assert len(reloaded.conversation.get_value("chart_history")) == 2
    finally:
        await turns.close()


async def test_handoff_racing_final_serializes_notice_before_push():
    context, _, sent, _, client = await turn(mode="stream")
    delivery = ActivityDelivery(context)
    await delivery.status("Working")
    handoff = asyncio.create_task(delivery.detach())
    await asyncio.sleep(0)
    final = asyncio.create_task(delivery.finish("Result", [Attachment(content_type="test", content={})]))
    assert await handoff
    await final
    assert sent[-1].text == HANDOVER_TEXT
    assert not sent[-1].attachments
    assert client.conversations.send_to_conversation.await_count == 1
    assert client.conversations.send_to_conversation.call_args.args[1].text == "Result"


async def test_finished_turn_does_not_send_handoff():
    context, _, sent, _, client = await turn()
    delivery = ActivityDelivery(context)
    await delivery.finish("Result", [])
    assert not await delivery.detach()
    assert [a.text for a in sent] == ["Result"]
    client.conversations.send_to_conversation.assert_not_awaited()


@pytest.mark.parametrize("fail_during", ["informative", "streaming", "final"])
async def test_sdk_stream_cancellation_is_not_reported_as_success(fail_during):
    context, *_ = await turn(channel="msteams")
    delivery = ActivityDelivery(context)
    send = context.adapter.send_activities.side_effect
    attempted = []

    async def failing_send(context, activities):
        for activity in activities:
            info = next(e for e in activity.entities if e.type == "streaminfo")
            attempted.append(info.stream_type)
            if info.stream_type == fail_during:
                raise PermissionError("403 Forbidden")
        return await send(context, activities)

    context.adapter.send_activities.side_effect = failing_send
    await delivery.status("Working")
    with pytest.raises(RuntimeError, match="cancelled"):
        await delivery.finish("Result", [])
    stages = ["informative", "streaming", "final"]
    assert attempted == stages[:stages.index(fail_during) + 1]
    assert not delivery.stream_context.final_sent


@pytest.mark.parametrize("fail_during", ["informative", "streaming"])
async def test_stream_transport_error_falls_back_to_one_plain_final(fail_during):
    context, _, sent, *_ = await turn(channel="msteams")
    delivery = ActivityDelivery(context)
    send = context.adapter.send_activities.side_effect
    attempted = []

    async def failing_send(context, activities):
        for activity in activities:
            info = next((e for e in activity.entities or [] if e.type == "streaminfo"), None)
            attempted.append(info.stream_type if info else "plain")
            if info and info.stream_type == fail_during:
                raise ConnectionError("500 Internal Server Error")
        return await send(context, activities)

    context.adapter.send_activities.side_effect = failing_send
    card = Attachment(content_type="application/vnd.microsoft.card.adaptive", content={})
    await delivery.status("Working")
    await delivery.status("Still working")
    await delivery.finish("Result", [card])
    stages = ["informative", "informative", "streaming"]
    assert attempted == stages[:stages.index(fail_during) + 1] + ["plain"]
    assert sent[-1].text == "Result" and sent[-1].attachments == [card]


async def test_copilot_stream_500_still_delivers_chart_and_one_error_free_turn():
    async def run(messages):
        add_chart()
        return SimpleNamespace(text="Summary")

    context, state, sent, *_ = await turn(channel="msteams:COPILOT")
    send = context.adapter.send_activities.side_effect

    async def failing_send(context, activities):
        if any(e.type == "streaminfo" for a in activities for e in a.entities or []):
            raise ConnectionError("500 Internal Server Error")
        return await send(context, activities)

    context.adapter.send_activities.side_effect = failing_send
    turns = runner(run, handoff=0.5)
    try:
        await turns.handle(context, state)
        assert [a.text for a in sent] == ["Summary"]
        assert len(sent[0].attachments) == 1
    finally:
        await turns.close()


async def test_failed_handoff_notice_does_not_lose_proactive_result(caplog):
    context, _, _, _, client = await turn()
    context.adapter.send_activities.side_effect = ConnectionError("Inbound channel gone")
    delivery = ActivityDelivery(context)
    assert await delivery.detach()
    await delivery.finish("Result", [])
    assert client.conversations.send_to_conversation.await_count == 1
    assert "handoff notice failed" in caplog.text


async def test_missing_push_context_stays_attached_without_claiming_handoff():
    async def run(messages):
        await asyncio.sleep(0.04)
        return SimpleNamespace(text="Result")

    context, state, sent, _, client = await turn(anonymous=True)
    turns = runner(run)
    await turns.handle(context, state)
    assert sent[-1].text == "Result"
    assert not any(a.text == HANDOVER_TEXT for a in sent)
    client.conversations.send_to_conversation.assert_not_awaited()
    await turns.close()


async def test_real_chart_service_reports_stages_and_keeps_non_activity_calls_quiet(monkeypatch):
    from artifact_storage import ArtifactStore
    from chart_service import ChartService

    monkeypatch.delenv("MOCK_API_URL", raising=False)
    artifacts = Mock(spec=ArtifactStore)
    artifacts.save = AsyncMock(return_value={
        "png": "https://example.invalid/chart.png", "svg": "https://example.invalid/chart.svg",
    })
    artifacts.close = AsyncMock()
    service = ChartService(artifacts)
    progress = AsyncMock()
    token = PROGRESS.set(progress)
    try:
        await service.schema()
        chart = await service.create(ChartRequest())
        assert chart.rows and chart.images["png"] and chart.adaptive_card
        assert [c.args[0] for c in progress.await_args_list] == [
            "Calling get_data_schema: reading the available sample sales dimensions and filters...",
            "Calling create_chart: querying the sample sales data...",
            "Calling create_chart: rendering your chart...",
            "Calling create_chart: saving the chart images and preparing the Adaptive Card...",
        ]
    finally:
        PROGRESS.reset(token)
        await service.close()
    await report_progress("No Activity caller")
    assert progress.await_count == 4


async def test_expect_replies_cannot_detach_into_a_dead_response_buffer():
    async def run(messages):
        await asyncio.sleep(0.04)
        add_chart()
        return SimpleNamespace(text="Result")

    context, state, sent, proactive, _ = await turn(mode="expectReplies")
    turns = runner(run)
    await turns.handle(context, state)
    assert len(context.buffered_reply_activities) == 1
    assert context.buffered_reply_activities[0].attachments
    assert context.buffered_reply_activities[0].text == "Result"
    assert not sent
    proactive.assert_not_awaited()
    await turns.close()


@pytest.mark.parametrize("failure,expected", [("timeout", TIMEOUT_TEXT), ("error", ERROR_TEXT)])
async def test_detached_errors_are_reported_via_push(failure, expected):
    release = asyncio.Event()

    async def run(messages):
        await release.wait()
        raise ValueError("Test data failure")

    context, state, sent, _, client = await turn()
    turns = runner(run, timeout=0.1)
    try:
        await turns.handle(context, state)
        assert sent[-1].text == HANDOVER_TEXT
        if failure == "error":
            release.set()
        await drain(turns)
        assert client.conversations.send_to_conversation.await_count == 1
        assert client.conversations.send_to_conversation.call_args.args[1].text == expected
    finally:
        await turns.close()


async def test_failed_push_is_logged_closed_and_not_retried(caplog):
    release = asyncio.Event()

    async def run(messages):
        await release.wait()
        return SimpleNamespace(text="Result")

    context, state, _, _, client = await turn()
    client.conversations.send_to_conversation.side_effect = ConnectionError("Delivery ambiguous")
    turns = runner(run)
    await turns.handle(context, state)
    release.set()
    await drain(turns)
    assert client.conversations.send_to_conversation.await_count == 1
    client.close.assert_awaited_once()
    assert "ConnectionError" in caplog.text
    await turns.close()


async def test_queued_turn_uses_latest_history_not_its_stale_inbound_snapshot():
    release = asyncio.Event()
    calls = []

    async def run(messages):
        calls.append([m.text for m in messages])
        if len(calls) == 1:
            await release.wait()
        return SimpleNamespace(text=f"Result {len(calls)}")

    storage = MemoryStorage()
    first = await turn(text="First", storage=storage)
    second = await turn(text="Second", storage=storage)
    turns = runner(run)
    try:
        await turns.handle(first[0], first[1])
        await turns.handle(second[0], second[1])
        assert len(calls) == 1
        release.set()
        await drain(turns)
        assert calls[1] == ["First", "Result 1\n", "Second"]
        _, reloaded, *_ = await turn(storage=storage)
        assert len(reloaded.conversation.get_value("chart_history")) == 4
    finally:
        await turns.close()


async def test_conversations_and_progress_contexts_are_isolated():
    seen = []

    async def run(messages):
        await asyncio.sleep(0)
        seen.append((messages[0].text, CALLER.get()))
        await report_progress(f"Processing {messages[0].text}")
        return SimpleNamespace(text=messages[0].text)

    a = await turn("A", text="Private A")
    b = await turn("B", text="Private B")
    turns = runner(run, handoff=0.5)
    await asyncio.gather(turns.handle(a[0], a[1]), turns.handle(b[0], b[1]))
    assert seen[0][1] is not seen[1][1]
    assert not any("Private B" in (v.text or "") for v in a[2])
    assert not any("Private A" in (v.text or "") for v in b[2])
    assert CALLER.get() is None and PROGRESS.get() is None
    await turns.close()


async def test_clear_cancels_detached_jobs_and_prevents_stale_history_or_chart():
    release = asyncio.Event()

    async def run(messages):
        await release.wait()
        return SimpleNamespace(text="Stale result")

    storage = MemoryStorage()
    first = await turn(storage=storage)
    turns = runner(run)
    await turns.handle(first[0], first[1])
    clear = await turn(text="/clear", storage=storage)
    await turns.handle(clear[0], clear[1])
    release.set()
    await drain(turns)
    first[4].conversations.send_to_conversation.assert_not_awaited()
    _, reloaded, *_ = await turn(storage=storage)
    assert reloaded.conversation.get_value("chart_history") == []
    assert "cancelled" in clear[2][-1].text
    await turns.close()


async def test_shutdown_cancels_detached_work():
    cancelled = asyncio.Event()

    async def run(messages):
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()

    context, state, _, _, client = await turn()
    turns = runner(run)
    await turns.handle(context, state)
    await turns.close()
    assert cancelled.is_set()
    assert not turns.tasks and not turns.conversations
    client.conversations.send_to_conversation.assert_not_awaited()


async def test_turn_arriving_during_clear_uses_empty_history_and_is_not_overwritten():
    cancelling = asyncio.Event()
    release_cancellation = asyncio.Event()
    seen = []

    async def run(messages):
        seen.append([m.text for m in messages])
        if messages[-1].text == "Blocked":
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                cancelling.set()
                await release_cancellation.wait()
                raise
        return SimpleNamespace(text=f"Result {messages[-1].text}")

    storage = MemoryStorage()
    turns = runner(run)
    try:
        old = await turn(text="Old", storage=storage)
        await turns.handle(old[0], old[1])
        blocked = await turn(text="Blocked", storage=storage)
        await turns.handle(blocked[0], blocked[1])
        clear = await turn(text="/clear", storage=storage)
        clear_task = asyncio.create_task(turns.handle(clear[0], clear[1]))
        await asyncio.wait_for(cancelling.wait(), 1)
        fresh = await turn(text="Fresh", storage=storage)
        fresh_task = asyncio.create_task(turns.handle(fresh[0], fresh[1]))
        await asyncio.sleep(0)
        release_cancellation.set()
        await asyncio.wait_for(asyncio.gather(clear_task, fresh_task), 1)
        await drain(turns)
        assert seen[-1] == ["Fresh"]
        _, reloaded, *_ = await turn(storage=storage)
        history = reloaded.conversation.get_value("chart_history")
        assert len(history) == 2 and history[0]["text"] == "Fresh"
    finally:
        release_cancellation.set()
        await turns.close()


async def test_active_work_capacity_rejects_without_starting_another_model_run():
    async def run(messages):
        await asyncio.Event().wait()

    turns = runner(run, timeout=5)
    try:
        for i in range(32):
            context, state, *_ = await turn(str(i))
            await turns.handle(context, state)
        context, state, sent, _, _ = await turn("overflow")
        await turns.handle(context, state)
        assert turns.agent.run.await_count == 32
        assert len(turns.tasks) == 32
        assert sent[-1].text == "The agent is busy. Please try again shortly."
    finally:
        await turns.close()


@pytest.mark.parametrize("options", [
    {"proactive_after": 36}, {"proactive_after": 0}, {"turn_timeout": 10},
    {"heartbeat_seconds": 21}, {"turn_timeout": float("inf")}, {"proactive_after": float("nan")},
])
def test_invalid_timing_configuration_is_rejected(options):
    with pytest.raises(ValueError):
        ActivityOptions(**options)


async def test_activity_upload_followups_clear_and_sender_isolation():
    seen = []

    async def run(messages):
        caller = CALLER.get()
        seen.append((caller.table.filename if caller.table else None, [message.text for message in messages]))
        return SimpleNamespace(text="Uploaded analysis" if caller.table else "Synthetic analysis")

    storage = MemoryStorage()
    turns = runner(run)
    data = base64.b64encode(b"Team,Value\nA,10\nB,20\n").decode()
    try:
        context, state, sent, *_ = await turn(text="", storage=storage)
        context.activity.attachments = [
            Attachment(name="private.csv", content_type="text/csv", content_url=f"data:text/csv;base64,{data}"),
        ]
        await turns.handle(context, state)
        await drain(turns)
        assert seen[0][0] == "private.csv"
        assert "Use get_file_schema" in seen[0][1][-1]
        assert sent[-1].text == "Uploaded analysis"
        assert not state.conversation.get_value("chart_history")
        follow = await turn(text="Show a line chart", storage=storage)
        await turns.handle(follow[0], follow[1])
        await drain(turns)
        assert seen[-1][0] == "private.csv"
        other = await turn(text="Other user", storage=storage)
        other[0].activity.from_property.id = "another-user"
        await turns.handle(other[0], other[1])
        await drain(turns)
        assert seen[-1] == (None, ["Other user"])
        clear = await turn(text="/clear", storage=storage)
        await turns.handle(clear[0], clear[1])
        after = await turn(text="No file now", storage=storage)
        await turns.handle(after[0], after[1])
        await drain(turns)
        assert seen[-1] == (None, ["No file now"])
    finally:
        await turns.close()


async def test_teams_html_message_rendering_is_not_treated_as_a_file():
    seen = []

    async def run(messages):
        seen.append(CALLER.get().table)
        return SimpleNamespace(text="Synthetic analysis")

    turns = runner(run)
    try:
        context, state, sent, *_ = await turn(text="Revenue by region")
        context.activity.attachments = [
            Attachment(content_type="text/html", content="<p>Revenue by region</p>"),
        ]
        await turns.handle(context, state)
        await drain(turns)
        assert seen == [None]
        assert sent[-1].text == "Synthetic analysis"
    finally:
        await turns.close()


async def test_bad_activity_file_is_actionable_without_a_model_call():
    async def run(messages):
        pytest.fail("A bad file must not invoke the model")

    turns = runner(run)
    try:
        context, state, sent, *_ = await turn(text="")
        context.activity.attachments = [
            Attachment(name="legacy.xls", content_type="application/octet-stream", content_url="https://invalid.test"),
        ]
        await turns.handle(context, state)
        await drain(turns)
        assert ".csv or .xlsx" in sent[-1].text
        assert not turns.agent.run.await_count
    finally:
        await turns.close()
