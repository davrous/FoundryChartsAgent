import asyncio
import json
import logging
import math
import os
from collections import OrderedDict
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from uuid import uuid4

from agent_framework import Agent, Content, Message
from agent_framework_foundry_hosting import ResponsesHostServer
from azure.ai.agentserver.activity import ActivityAgentServerHost
from microsoft_agents.activity import Activity, Attachment
from microsoft_agents.hosting.core import TurnContext, TurnState
from microsoft_agents.hosting.core.storage import MemoryStorage
from pydantic import ValidationError

from activity_delivery import ActivityDelivery, StreamContext, TeamsThread
from agent import CALLER, Caller
from contracts import ChartBundle, ChartRequest, FileChartRequest
from file_inputs import FILE_NOTICE, activity_file, describe_activity
from progress import PROGRESS
from tabular import FileInputError, Table
import teams_widget as widgets

logger = logging.getLogger(__name__)

ERROR_TEXT = "The chart request failed. Check the agent logs and try again."
TIMEOUT_TEXT = "The chart request timed out. Please narrow the question and try again."
EXPIRED_TEXT = "This chart expired or was cleared. Request a new chart."
WIDGETS_KEY = "chart_widgets"
MAX_TRAIL = 8


class DurableStorage(MemoryStorage):
    """MemoryStorage mirrored to the hosted session's persistent $HOME volume.

    Foundry deprovisions idle sessions; this keeps Activity history and widget
    references available when the session resumes in a new container.
    """

    def __init__(self, path: Path) -> None:
        self.path = path
        try:
            state = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            state = {}
        except (OSError, ValueError) as error:
            logger.warning("Activity state could not be read; starting empty (%s)", type(error).__name__)
            state = {}
        super().__init__(state if isinstance(state, dict) else {})

    async def write(self, changes) -> None:
        await super().write(changes)
        self._flush()

    async def delete(self, keys) -> None:
        await super().delete(keys)
        self._flush()

    def _flush(self) -> None:
        # Synchronous with no await, so no other coroutine can interleave a write.
        temporary = self.path.with_name(self.path.name + ".tmp")
        try:
            temporary.write_text(json.dumps(self._memory, separators=(",", ":")), encoding="utf-8")
            os.replace(temporary, self.path)
        except (OSError, TypeError, ValueError) as error:
            logger.warning("Activity state could not be persisted (%s)", type(error).__name__)


def activity_storage() -> MemoryStorage:
    if not os.getenv("FOUNDRY_HOSTING_ENVIRONMENT"):
        return MemoryStorage()
    path = Path.home() / ".charts_activity_state.json"
    logger.info("Activity conversation state persisted under the session home directory")
    return DurableStorage(path)


@dataclass(frozen=True)
class ActivityOptions:
    proactive_after: float = 35
    heartbeat_seconds: float = 15
    turn_timeout: float = 100

    def __post_init__(self) -> None:
        if not all(math.isfinite(value) and value > 0 for value in (
            self.proactive_after, self.heartbeat_seconds, self.turn_timeout,
        )):
            raise ValueError("Activity timing options must be finite positive seconds")
        if self.proactive_after > 35 or self.proactive_after >= self.turn_timeout:
            raise ValueError("Activity handoff must be at most 35 seconds and earlier than the turn timeout")
        if self.heartbeat_seconds > 20:
            raise ValueError("Activity heartbeat must be at most 20 seconds")

    @classmethod
    def from_env(cls) -> "ActivityOptions":
        return cls(
            proactive_after=float(os.getenv("ACTIVITY_PROACTIVE_AFTER_SECONDS", "35")),
            heartbeat_seconds=float(os.getenv("ACTIVITY_KEEPALIVE_SECONDS", "15")),
            turn_timeout=float(os.getenv("ACTIVITY_TURN_TIMEOUT_SECONDS", "100")),
        )


@dataclass
class Conversation:
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    history: list[dict[str, str]] | None = None
    generation: int = 0
    tasks: set[asyncio.Task[None]] = field(default_factory=set)
    table: Table | None = None
    widgets: OrderedDict[str, ChartBundle] = field(default_factory=OrderedDict)
    # Previous drill levels per widget, oldest first, so Back can restore them.
    trails: dict[str, list[ChartBundle]] = field(default_factory=dict)


class ActivityTurns:
    def __init__(self, agent: Agent, options: ActivityOptions) -> None:
        self.agent = agent
        self.options = options
        self.conversations: OrderedDict[tuple[str, ...], Conversation] = OrderedDict()
        self.tasks: set[asyncio.Task[None]] = set()
        self.closed = False

    @staticmethod
    def _key(context: TurnContext) -> tuple[str, ...]:
        activity = context.activity
        if activity.conversation is None or not activity.conversation.id:
            raise ValueError("Activity requires a conversation id")
        thread = TeamsThread.from_context(context)
        return (
            activity.service_url or "",
            activity.channel_id.channel if activity.channel_id else "",
            widgets.tenant_id(context),
            thread.conversation_id if thread else activity.conversation.id,
            thread.root_id if thread else "",
            (activity.recipient.id or "") if activity.recipient else "",
            (activity.from_property.id or "") if activity.from_property else "",
        )

    @staticmethod
    def _history_key(key: tuple[str, ...]) -> str:
        return "chart_history:" + json.dumps(key[1:], separators=(",", ":")) if key[4] else "chart_history"

    @staticmethod
    def _binding(key: tuple[str, ...]) -> str:
        return json.dumps(key[1:-1], separators=(",", ":"))

    @staticmethod
    def _remember_widget(
        state: TurnState, binding: str, widget_id: str, bundle: ChartBundle, trail: list[ChartBundle] | None = None,
    ) -> None:
        records = [
            record for record in state.conversation.get_value(WIDGETS_KEY) or []
            if isinstance(record, dict) and record.get("id") != widget_id
        ]
        # File-derived data stays in process memory; image/card fields would persist SAS URLs.
        if not isinstance(bundle.request, FileChartRequest):
            records.append({
                "id": widget_id, "binding": binding,
                "bundle": bundle.model_dump(mode="json", exclude={"images", "adaptive_card"}),
                "trail": [item.model_dump(mode="json", exclude={"images", "adaptive_card"}) for item in trail or []],
            })
        state.conversation.set_value(WIDGETS_KEY, records[-widgets.MAX_WIDGETS:])

    @staticmethod
    def _stored_widget(
        state: TurnState, binding: str, widget_id: str,
    ) -> tuple[ChartBundle, list[ChartBundle]] | None:
        record = next((
            record for record in state.conversation.get_value(WIDGETS_KEY) or []
            if isinstance(record, dict) and record.get("id") == widget_id and record.get("binding") == binding
        ), None)
        if record is None:
            return None
        try:
            bundle, *trail = (
                ChartBundle.model_validate({**item, "images": {}, "adaptive_card": {}})
                for item in [record["bundle"], *(record.get("trail") or [])]
            )
            return bundle, trail
        except (KeyError, TypeError, ValidationError):
            logger.warning("Stored chart widget record is invalid")
            return None

    def _conversation(self, context: TurnContext) -> Conversation:
        key = self._key(context)
        if key not in self.conversations:
            if len(self.conversations) >= 128:
                idle = next((k for k, v in self.conversations.items() if not v.tasks and not v.lock.locked()), None)
                if idle is None:
                    raise RuntimeError("Activity conversation capacity exceeded")
                del self.conversations[idle]
            self.conversations[key] = Conversation()
        self.conversations.move_to_end(key)
        return self.conversations[key]

    async def handle(self, context: TurnContext, state: TurnState) -> None:
        delivery = ActivityDelivery(context)
        slot = self._conversation(context)
        prompt = context.activity.text or ""
        if prompt.strip().lower() == "/clear":
            slot.generation += 1
            slot.history = []
            slot.table = None
            slot.widgets.clear()
            slot.trails.clear()
            key = self._key(context)
            binding = self._binding(key)
            # Persisted widgets are conversation-scoped, so clear sibling in-memory caches too.
            for other_key, other in self.conversations.items():
                if other_key[1:-1] == key[1:-1]:
                    other.widgets.clear()
                    other.trails.clear()
            for task in list(slot.tasks):
                task.cancel()
            await asyncio.gather(*list(slot.tasks), return_exceptions=True)
            async with slot.lock:
                state.conversation.set_value(self._history_key(key), slot.history)
                state.conversation.set_value(WIDGETS_KEY, [
                    record for record in state.conversation.get_value(WIDGETS_KEY) or []
                    if isinstance(record, dict) and record.get("binding") != binding
                ])
                await state.save(context, force=True)
                scope = "thread" if TeamsThread.from_context(context) else "conversation"
                await delivery.finish(f"Cleared this {scope}'s chart history and cancelled pending charts.", [])
            return
        caller = Caller(output="activity")
        value = context.activity.value
        if isinstance(value, dict) and value.get("action") == "drill":
            try:
                caller.request = ChartRequest.model_validate(value.get("request"))
            except ValidationError:
                logger.warning("Invalid Activity drill-down request")
                await delivery.finish("The drill-down request is invalid. Request a new chart.", [])
                return
            prompt = f"Render this drill-down: {caller.request.model_dump_json()}"
        if not prompt.strip() and context.activity.attachments:
            prompt = "Analyze the uploaded table and create a useful chart."
        if not prompt.strip():
            await delivery.finish("Ask for a chart, for example: revenue by region.", [])
            return
        if self.closed or len(self.tasks) >= 32:
            logger.warning("Activity work rejected: shutdown or active-turn capacity reached")
            await delivery.finish("The agent is busy. Please try again shortly.", [])
            return
        generation = slot.generation
        task = asyncio.create_task(self._run(context, state, slot, generation, caller, prompt, delivery))
        self.tasks.add(task)
        slot.tasks.add(task)
        task.add_done_callback(lambda completed: self._completed(completed, slot))
        try:
            done, _ = await asyncio.wait({task}, timeout=self.options.proactive_after)
            if done:
                await task
            elif await delivery.detach():
                logger.info("Activity turn handed over to proactive delivery")
            else:
                logger.info("Activity turn remains attached: completed or no push capability")
                await task
        except asyncio.CancelledError:
            if not delivery.detached:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
            raise

    async def _run(
        self, context: TurnContext, state: TurnState, slot: Conversation, generation: int,
        caller: Caller, prompt: str, delivery: ActivityDelivery,
    ) -> None:
        token = CALLER.set(caller)
        progress_token = PROGRESS.set(delivery.status)
        keepalive = asyncio.create_task(delivery.heartbeat(self.options.heartbeat_seconds))
        try:
            async with asyncio.timeout(self.options.turn_timeout):
                await delivery.status(
                    "Finishing the previous request first..." if slot.lock.locked()
                    else "Understanding your chart request..."
                )
                async with slot.lock:
                    if generation != slot.generation:
                        await delivery.finish("This request was cancelled by /clear.", [])
                        return
                    logger.info(
                        "Activity message shape: %s",
                        json.dumps(describe_activity(context.activity), separators=(",", ":"), default=str),
                    )
                    if context.activity.attachments:
                        table = await activity_file(context.activity.attachments)
                        if table is not None:
                            slot.table = table
                            slot.history = []
                    caller.table = slot.table
                    if caller.table is not None and caller.request is None:
                        prompt += "\n\n" + FILE_NOTICE
                    history = list(
                        slot.history if slot.history is not None
                        else state.conversation.get_value(self._history_key(self._key(context))) or []
                    )
                    messages = [Message(m["role"], [Content.from_text(m["text"])]) for m in history]
                    messages.append(Message("user", [Content.from_text(prompt)]))
                    response = await self.agent.run(messages)
                    if generation != slot.generation:
                        return
                    text = response.text or "Chart ready."
                    widget_messages = []
                    if caller.bundles:
                        logger.info(
                            "Activity chart experience: %s (sub-channel=%s)",
                            "html_widget" if widgets.enabled(context) else "adaptive_card",
                            widgets.sub_channel(context) or "none",
                        )
                    if caller.bundles and widgets.enabled(context):
                        widgets.require_teams(context)
                        binding = self._binding(self._key(context))
                        for bundle in caller.bundles:
                            widget_id = uuid4().hex
                            widget_messages.append(widgets.markdown(widget_id))
                            slot.widgets[widget_id] = bundle
                            self._remember_widget(state, binding, widget_id, bundle)
                        while len(slot.widgets) > widgets.MAX_WIDGETS:
                            evicted, _ = slot.widgets.popitem(last=False)
                            slot.trails.pop(evicted, None)
                    attachments = [] if widget_messages else [Attachment(
                        content_type="application/vnd.microsoft.card.adaptive",
                        content=bundle.adaptive_card,
                    ) for bundle in caller.bundles]
                    await delivery.finish(text, attachments, widget_messages)
                    history.extend([
                        {"role": "user", "text": prompt},
                        {"role": "assistant", "text": text + "\n" + "\n".join(
                            b.request.model_dump_json() for b in caller.bundles
                        )},
                    ])
                    slot.history = history[-12:]
                    if caller.table is None:
                        state.conversation.set_value(self._history_key(self._key(context)), slot.history)
                    # Detached work finishes after AgentApplication's automatic state save.
                    await state.save(context, force=True)
        except widgets.WidgetError as error:
            logger.warning("Teams chart widget configuration rejected")
            if not delivery.finished:
                await delivery.finish(str(error), [])
        except FileInputError as error:
            logger.warning("Activity file input rejected: %s", error)
            if not delivery.finished:
                await delivery.finish(str(error), [])
        except TimeoutError:
            logger.error("Activity chart turn exceeded its work deadline")
            if not delivery.finished:
                await delivery.finish(TIMEOUT_TEXT, [])
        except asyncio.CancelledError:
            if generation != slot.generation:
                if not delivery.finished and not delivery.detached:
                    await delivery.finish("This request was cancelled by /clear.", [])
                return
            raise
        except Exception as error:
            logger.error("Activity chart work or delivery failed (%s)", type(error).__name__)
            if not delivery.finished:
                await delivery.finish(ERROR_TEXT, [])
        finally:
            keepalive.cancel()
            with suppress(asyncio.CancelledError):
                await keepalive
            PROGRESS.reset(progress_token)
            CALLER.reset(token)

    async def handle_widget(self, context: TurnContext, state: TurnState) -> None:
        try:
            widgets.require_teams(context)
            if not widgets.enabled(context):
                raise widgets.WidgetError("HTML Widgets are disabled. Request a new Adaptive Card chart.")
            if self.closed:
                raise widgets.WidgetError("The agent is shutting down. Please retry.")
            value = context.activity.value
            if not isinstance(value, dict) or value.get("name") not in {"load_chart", "drill_chart", "back_chart"}:
                raise widgets.WidgetError("This widget only supports loading, drilling into and going back in charts.")
            arguments = value.get("arguments")
            if not isinstance(arguments, dict) or not isinstance(arguments.get("id"), str):
                raise widgets.WidgetError("The chart widget identifier is invalid.")
            widget_id = arguments["id"]
            # Widget invokes do not reliably carry the originating user's identity,
            # and Teams may relay them through a different regional service URL.
            binding_key = self._key(context)[1:-1]
            binding = json.dumps(binding_key, separators=(",", ":"))
            entry = next((
                (key, item) for key, item in self.conversations.items()
                if key[1:-1] == binding_key and widget_id in item.widgets
            ), None)
            stored = None
            if entry is None:
                # After an idle resume or restart, the process cache is empty but session state survives.
                stored = self._stored_widget(state, binding, widget_id)
                if stored is None:
                    raise widgets.WidgetError(EXPIRED_TEXT)
                entry = next((
                    (key, item) for key, item in self.conversations.items() if key[1:-1] == binding_key
                ), None) or (self._key(context), self._conversation(context))
            key, slot = entry
            self.conversations.move_to_end(key)
            generation = slot.generation
            if slot.lock.locked():
                raise widgets.WidgetError("This conversation is busy. Please retry after the current chart.")
            async with asyncio.timeout(min(25, self.options.turn_timeout)):
                async with slot.lock:
                    if stored is None:
                        bundle, trail = slot.widgets.get(widget_id), slot.trails.get(widget_id, [])
                    else:
                        bundle, trail = stored
                    if bundle is None or generation != slot.generation:
                        raise widgets.WidgetError(EXPIRED_TEXT)
                    if value["name"] in {"drill_chart", "back_chart"}:
                        if value["name"] == "drill_chart":
                            if isinstance(bundle.request, FileChartRequest) or slot.table is not None:
                                raise widgets.WidgetError("Use a follow-up question to explore uploaded columns.")
                            request = ChartRequest.model_validate(arguments.get("request"))
                            caller = Caller(output="activity", request=request)
                            token = CALLER.set(caller)
                            try:
                                await self.agent.run([Message("user", [Content.from_text("Render this drill-down.")])])
                            finally:
                                CALLER.reset(token)
                            if len(caller.bundles) != 1:
                                raise widgets.WidgetError("The agent did not return the requested chart.")
                            trail = [*trail, bundle][-MAX_TRAIL:]
                            bundle = caller.bundles[0]
                            note = f"Render this drill-down: {request.model_dump_json()}"
                        else:
                            if not trail:
                                raise widgets.WidgetError("This chart is already at the top level.")
                            *trail, bundle = trail
                            note = "Go back to the previous chart."
                        if generation != slot.generation or self.closed:
                            raise widgets.WidgetError("This chart was cleared while loading. Request a new chart.")
                        if stored is None:
                            slot.widgets[widget_id] = bundle
                            slot.trails[widget_id] = trail
                        self._remember_widget(state, binding, widget_id, bundle, trail)
                        history = slot.history if slot.history is not None else (
                            state.conversation.get_value(self._history_key(key)) or []
                        )
                        slot.history = [
                            *history,
                            {"role": "user", "text": note},
                            {"role": "assistant", "text": bundle.summary + "\n" + bundle.request.model_dump_json()},
                        ][-12:]
                        state.conversation.set_value(self._history_key(key), slot.history)
                        # Widget invokes may omit the sender, so user-scoped state cannot be saved.
                        await state.conversation.save(context, force=True)
                    if generation != slot.generation or self.closed:
                        raise widgets.WidgetError("This chart was cleared while loading. Request a new chart.")
                    body = widgets.tool_response(widgets.result(widget_id, bundle, len(trail)))
        except (widgets.WidgetError, ValidationError) as error:
            logger.warning("Teams chart widget request rejected (%s)", type(error).__name__)
            text = str(error) if isinstance(error, widgets.WidgetError) else "The drill-down request is invalid."
            body = widgets.tool_response(error=text)
        except Exception as error:
            logger.error("Teams chart widget request failed (%s)", type(error).__name__)
            body = widgets.tool_response(error="The chart could not be loaded. Please retry or request a new chart.")
        await context.send_activity(Activity(type="invokeResponse", value={"status": 200, "body": body}))

    def _completed(self, task: asyncio.Task[None], slot: Conversation) -> None:
        self.tasks.discard(task)
        slot.tasks.discard(task)
        if task.cancelled():
            logger.warning("Activity work cancelled before completion")
        elif (error := task.exception()) is not None:
            logger.error("Activity background delivery failed (%s)", type(error).__name__)

    async def close(self) -> None:
        self.closed = True
        for task in list(self.tasks):
            task.cancel()
        await asyncio.gather(*list(self.tasks), return_exceptions=True)
        self.conversations.clear()


class ChartAgentHost(ActivityAgentServerHost, ResponsesHostServer):
    activity_turns: ActivityTurns


def build_host(agent: Agent) -> ChartAgentHost:
    host = ChartAgentHost(agent=agent, storage=activity_storage())
    host.activity_turns = ActivityTurns(agent, ActivityOptions.from_env())
    host.agent_app.activity("message")(host.activity_turns.handle)
    host.agent_app.add_route(
        lambda context: context.activity.type == "invoke" and context.activity.name == widgets.INVOKE_NAME,
        host.activity_turns.handle_widget, is_invoke=True,
    )

    @host.agent_app.error
    async def on_error(context: TurnContext, error: Exception) -> None:
        logger.error("Activity chart request failed (%s)", type(error).__name__)
        # A new stream would repeat the failure that brought us here; reply once, best-effort.
        try:
            await StreamContext(context).send_activity(Activity(type="message", text=ERROR_TEXT))
        except Exception as send_error:
            logger.error("Activity error reply failed (%s)", type(send_error).__name__)

    return host
