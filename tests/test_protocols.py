import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import httpx
import pytest
from starlette.testclient import TestClient

from contracts import ChartBundle, ChartRequest, ChartRow


@pytest.mark.parametrize("dev_mode, port, expected_port", [
    ("true", None, "8088"),
    ("false", None, "8088"),
    ("true", "9091", "9091"),
])
def test_agent_port_default_and_override(dev_mode, port, expected_port):
    environment = {**os.environ, "CHARTS_DEV_MODE": dev_mode}
    environment.pop("PORT", None)
    if port is not None:
        environment["PORT"] = port
    result = subprocess.run(
        [sys.executable, "-c", (
            "import os\n"
            "from unittest.mock import patch\n"
            "with patch('dotenv.load_dotenv'):\n"
            "    import main\n"
            "print(os.environ['PORT'])\n"
        )],
        cwd=Path(__file__).resolve().parents[1] / "src" / "charts_agent",
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == expected_port


def bundle(request: ChartRequest) -> ChartBundle:
    return ChartBundle(
        id="example", request=request, title=request.title, summary=f"Synthetic data: {request.title}",
        rows=[ChartRow(x="Europe", y=10)], vega_lite={"data": {"values": [{"x": "Europe", "y": 10}]}},
        images={"png": "https://example.invalid/test.png", "svg": "https://example.invalid/test.svg"},
        adaptive_card={"type": "AdaptiveCard", "version": "1.5", "body": [
            {"type": "Chart.VerticalBar", "data": [{"x": "Europe", "y": 10}],
             "fallback": {"type": "Image", "url": "https://example.invalid/test.png"}},
        ]},
        adaptive_supported=True, fallback_reason=None,
    )


@pytest.fixture
def host(monkeypatch, tmp_path):
    monkeypatch.setenv("CHARTS_DEV_MODE", "true")
    monkeypatch.setenv("ARTIFACT_MODE", "local")
    monkeypatch.setenv("ARTIFACT_DIRECTORY", str(tmp_path))
    monkeypatch.setenv("FOUNDRY_PROJECT_ENDPOINT", "https://example.services.ai.azure.com/api/projects/test")
    monkeypatch.setenv("AZURE_AI_MODEL_DEPLOYMENT_NAME", "test")
    monkeypatch.setenv("OTEL_SDK_DISABLED", "true")
    from chart_service import ChartService
    from main import create_app
    from progress import report_progress

    async def create(self, request):
        await report_progress("Calling create_chart: querying the sample sales data...")
        await report_progress("Calling create_chart: rendering your chart...")
        await report_progress("Calling create_chart: saving the chart images and preparing the Adaptive Card...")
        return bundle(request)

    monkeypatch.setattr(ChartService, "create", create)
    return create_app()


def request_body(mode="static", title="By region", stream=False):
    return {
        "input": "Render requested chart",
        "stream": stream,
        "metadata": {
            "chart_output": mode,
            "chart_request": ChartRequest(title=title).model_dump_json(),
        },
    }


def output_text(payload):
    return "\n".join(
        content.get("text", "")
        for item in payload["output"]
        for content in item.get("content", [])
        if content.get("type") == "output_text"
    )


def test_chart_output_appends_grounded_analysis_after_artifacts():
    from agent import chart_text

    text = chart_text(
        [bundle(ChartRequest(title="Regional trend"))],
        "static",
        "### What stands out\n\n- Europe leads the synthetic data.\n\n"
        "**Decision prompt:** Drill into Europe by country.",
    )
    assert text.index("![Chart]") < text.index("### What stands out")
    assert "Europe leads the synthetic data." in text
    assert "Drill into Europe by country." in text


def test_default_responses_static_image(host):
    body = request_body()
    del body["metadata"]["chart_output"]
    with TestClient(host) as client:
        response = client.post("/responses", json=body)
    assert response.status_code == 200, response.text
    text = output_text(response.json())
    assert "![Chart](https://example.invalid/test.png)" in text
    assert "```chart" not in text
    assert "Chart.VerticalBar" not in text


def test_explicit_interactive_payload(host):
    with TestClient(host) as client:
        response = client.post("/responses", json=request_body("interactive"))
    assert response.status_code == 200, response.text
    text = output_text(response.json())
    payload = json.loads(text.split("```chart\n")[1].split("\n```")[0])
    assert ChartBundle.model_validate(payload).request.title == "By region"


def test_responses_stream_contains_completed_chart(host):
    with TestClient(host) as client:
        response = client.post("/responses", json=request_body(stream=True))
    assert response.status_code == 200
    assert "response.completed" in response.text
    assert "response.output_text.delta" in response.text
    assert "Calling create_chart:" not in response.text
    assert "https://example.invalid/test.png" in response.text
    assert "response.failed" not in response.text
    events = [
        json.loads(line.removeprefix("data: "))
        for line in response.text.splitlines()
        if line.startswith("data: ")
    ]
    completed = next(event["response"] for event in events if event["type"] == "response.completed")
    final_text = output_text(completed)
    assert "Calling create_chart:" not in final_text
    assert "![Chart](https://example.invalid/test.png)" in final_text


@pytest.mark.parametrize("metadata", [
    {"chart_output": "html"},
    {"chart_request": "not json"},
    {"chart_request": '{"kind":"execute_code"}'},
    ["not-an-object"],
])
def test_invalid_caller_metadata_rejected(host, metadata):
    with TestClient(host) as client:
        response = client.post("/responses", json={"input": "chart", "metadata": metadata})
    assert response.status_code == 422
    assert "error" in response.json()


async def test_request_context_isolated(host):
    import asyncio

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=host), base_url="http://local") as client:
        responses = await asyncio.gather(
            client.post("/responses", json=request_body("static", "Private A")),
            client.post("/responses", json=request_body("interactive", "Private B")),
        )
    a, b = (output_text(r.json()) for r in responses)
    assert "Private A" in a and "Private B" not in a and "```chart" not in a
    assert "Private B" in b and "Private A" not in b and "```chart" in b


def test_activity_drill_returns_native_card(host):
    with TestClient(host) as client:
        response = client.post("/activity/messages", json={
            "type": "message", "id": "test-message", "channelId": "emulator",
            "serviceUrl": "http://localhost:56150/_connector",
            "from": {"id": "user"}, "recipient": {"id": "bot"},
            "conversation": {"id": "test-conversation"},
            "deliveryMode": "expectReplies",
            "value": {"action": "drill", "request": ChartRequest().model_dump()},
        })
    assert response.status_code == 200, response.text
    activities = response.json()["activities"]
    messages = [activity for activity in activities if activity["type"] == "message"]
    assert len(messages) == 1
    assert messages[0]["text"] == bundle(ChartRequest()).summary
    assert messages[0]["attachments"]
    attachments = [a for activity in activities for a in activity.get("attachments", [])]
    assert attachments[0]["contentType"] == "application/vnd.microsoft.card.adaptive"
    assert attachments[0]["content"]["body"][0]["type"] == "Chart.VerticalBar"


def test_widget_invoke_route_returns_tool_error_instead_of_unsupported_invoke(host):
    with TestClient(host) as client:
        response = client.post("/activity/messages", json={
            "type": "invoke", "name": "htmlwidget/calltool", "id": "test-invoke",
            "channelId": "emulator", "serviceUrl": "http://localhost:56150/_connector",
            "from": {"id": "user"}, "recipient": {"id": "bot"},
            "conversation": {"id": "test-conversation"},
            "value": {"name": "load_chart", "arguments": {"id": "unknown"}},
        })
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["responseType"] == "htmlwidget/calltoolresult"
    assert body["callToolResult"]["isError"]
    assert "authenticated Teams" in body["callToolResult"]["content"][0]["text"]


async def test_framework_tool_revalidates_nested_model(host):
    from agent import CALLER, Caller, create_agent
    from artifact_storage import ArtifactStore
    from chart_service import ChartService

    service = ChartService(ArtifactStore())
    agent = create_agent(service, "https://example.services.ai.azure.com/api/projects/test", "test")
    chart_tool = agent.default_options["tools"][1]
    caller = Caller()
    token = CALLER.set(caller)
    try:
        await chart_tool.invoke(arguments={"request": {"kind": "bar", "title": "Tool chart"}})
        assert caller.bundles[0].request.title == "Tool chart"
    finally:
        CALLER.reset(token)
        await service.close()


async def test_reasoning_summary_requested_from_model(host, monkeypatch):
    from agent import create_agent
    from agent_framework.foundry import FoundryChatClient
    from artifact_storage import ArtifactStore
    from azure.ai.projects.aio import AIProjectClient
    from chart_service import ChartService
    from openai import AsyncOpenAI

    requests = []

    def respond(request):
        assert request.url.path == "/v1/responses"
        requests.append(json.loads(request.content))
        return httpx.Response(200, json={
            "id": "resp-reasoning", "object": "response", "created_at": 0,
            "model": "test", "status": "completed", "error": None,
            "parallel_tool_calls": False, "tool_choice": "auto", "tools": [],
            "output": [
                {"id": "rs-test", "type": "reasoning", "encrypted_content": "opaque-test",
                 "summary": [{"type": "summary_text", "text": "I compared the requested groups."}]},
                {"id": "msg-test", "type": "message", "role": "assistant", "status": "completed",
                 "content": [{"type": "output_text", "text": "I can compare groups.", "annotations": []}]},
            ],
            "usage": {
                "input_tokens": 10, "output_tokens": 10, "total_tokens": 20,
                "input_tokens_details": {"cached_tokens": 0},
                "output_tokens_details": {"reasoning_tokens": 3},
            },
        })

    async with AsyncOpenAI(
        api_key="test-key", base_url="https://model.invalid/v1",
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(respond)),
    ) as model_client:
        project = Mock(spec=AIProjectClient)
        project.get_openai_client.return_value = model_client
        monkeypatch.setattr(
            "agent.FoundryChatClient", lambda **kwargs: FoundryChatClient(project_client=project, **kwargs),
        )
        service = ChartService(ArtifactStore())
        try:
            agent = create_agent(service, "https://example.services.ai.azure.com/api/projects/test", "test")
            response = await agent.run("Describe which groups you would compare.")
        finally:
            await service.close()

    assert len(requests) == 1
    assert requests[0]["reasoning"] == {"effort": "medium", "summary": "auto"}
    assert requests[0]["store"] is False
    assert requests[0]["parallel_tool_calls"] is False
    assert "reasoning.encrypted_content" in requests[0]["include"]
    assert any(
        content.type == "text_reasoning" and content.text == "I compared the requested groups."
        for message in response.messages for content in message.contents
    )


async def test_progress_delay_applies_only_when_streaming_reporter_is_active(monkeypatch):
    from progress import PROGRESS, report_progress

    monkeypatch.setenv("TOOL_PROGRESS_DELAY_SECONDS", "2")
    reporter = AsyncMock()
    token = PROGRESS.set(reporter)
    try:
        with patch("progress.asyncio.sleep", new=AsyncMock()) as sleep:
            await report_progress("Calling create_chart: querying...")
        reporter.assert_awaited_once_with("Calling create_chart: querying...")
        sleep.assert_awaited_once_with(2.0)
    finally:
        PROGRESS.reset(token)

    with patch("progress.asyncio.sleep", new=AsyncMock()) as sleep:
        await report_progress("No streaming reporter")
    sleep.assert_not_awaited()


@pytest.mark.parametrize("value", ["invalid", "-1", "11", "nan", "inf"])
def test_progress_delay_rejects_invalid_values(monkeypatch, value):
    from progress import progress_delay_seconds

    monkeypatch.setenv("TOOL_PROGRESS_DELAY_SECONDS", value)
    with pytest.raises(ValueError, match="between 0 and 10"):
        progress_delay_seconds()


async def test_stream_creates_and_consumes_upstream_in_producer_context(monkeypatch):
    from agent_framework import AgentResponse, AgentResponseUpdate, Content, ResponseStream
    from agent import ChartOutputMiddleware
    from progress import report_progress

    monkeypatch.setenv("TOOL_PROGRESS_DELAY_SECONDS", "0")

    async def upstream():
        yield AgentResponseUpdate(contents=[
            Content.from_function_call(call_id="call-1", name="create_chart", arguments={}),
        ])
        await report_progress("Calling create_chart: querying...")
        yield AgentResponseUpdate(contents=[
            Content.from_function_result(call_id="call-1", result="done"),
        ])
        yield AgentResponseUpdate(contents=[
            Content.from_text("### What stands out\n\n- Europe leads the synthetic data."),
        ])

    context = SimpleNamespace(stream=True, result=None)
    called = False

    async def call_next():
        nonlocal called
        called = True
        context.result = ResponseStream(upstream(), finalizer=AgentResponse.from_updates)

    middleware = ChartOutputMiddleware(AsyncMock())
    await middleware.process(context, call_next)
    assert called is False
    updates = [update async for update in context.result]
    assert called is True
    assert [content.type for update in updates for content in update.contents] == [
        "function_call", "function_result", "text",
    ]
    assert updates[-1].contents[0].text.startswith("### What stands out")


async def test_stream_honours_completed_text_replacing_deltas():
    from agent_framework import AgentResponse, AgentResponseUpdate, Content, ResponseStream
    from agent import ChartOutputMiddleware

    async def upstream():
        for delta in ("### Insight", "\n\n- Europe leads."):
            yield AgentResponseUpdate(message_id="msg-1", contents=[Content.from_text(delta, merge_mode="append")])
        yield AgentResponseUpdate(message_id="msg-1", contents=[
            Content.from_text("### Insight\n\n- Europe leads.", merge_mode="replace"),
        ])

    context = SimpleNamespace(stream=True, result=None)

    async def call_next():
        context.result = ResponseStream(upstream(), finalizer=AgentResponse.from_updates)

    await ChartOutputMiddleware(AsyncMock()).process(context, call_next)
    updates = [update async for update in context.result]
    assert updates[-1].contents[0].text.count("Europe leads") == 1
