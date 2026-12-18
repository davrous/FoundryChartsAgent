import asyncio
import logging
from dataclasses import dataclass
from time import monotonic
from urllib.parse import quote

from microsoft_agents.activity import (
    Activity, Attachment, Channels, ConversationReference, DeliveryModes, ResourceResponse, StreamInfo,
)
from microsoft_agents.hosting.core import ChannelServiceAdapter, ClaimsIdentity, ConnectorClientBase, TurnContext
from microsoft_agents.hosting.core.app.streaming.streaming_response import StreamingResponse
from microsoft_agents.hosting.core.channel_adapter import ChannelAdapter
from microsoft_agents.hosting.core.connector.client.connector_client import ConnectorClient

logger = logging.getLogger(__name__)

HANDOVER_TEXT = (
    "This is taking a little longer. I'll keep working in the background "
    "and send the chart here when it is ready."
)


@dataclass(frozen=True)
class TeamsThread:
    conversation_id: str
    root_id: str

    @classmethod
    def from_context(cls, context: TurnContext) -> "TeamsThread | None":
        activity = context.activity
        data = activity.channel_data
        if not activity.channel_id or activity.channel_id.channel != Channels.ms_teams or not isinstance(data, dict):
            return None
        container = data.get(
            "channel" if activity.conversation and activity.conversation.conversation_type == "channel" else "chat"
        )
        chain = data.get("replyChain")
        container_id = container.get("id") if isinstance(container, dict) else None
        root_id = chain.get("id") if isinstance(chain, dict) else None
        if not isinstance(container_id, str) or not container_id or not isinstance(root_id, str) or not root_id:
            return None
        return cls(container_id, root_id)


class StreamContext(TurnContext):
    """Route thread replies and observe errors the streaming SDK consumes."""

    def __init__(self, context: TurnContext) -> None:
        super().__init__(context)
        self.source = context
        self.thread = TeamsThread.from_context(context)
        self.sender = ProactiveSender.capture(context) if self.thread else None
        self.send_error: Exception | None = None
        self.final_sent = False

    async def send_activities(self, activities: list[Activity]) -> list[ResourceResponse]:
        try:
            if self.thread and self.activity.delivery_mode != DeliveryModes.expect_replies:
                if self.sender is None:
                    raise RuntimeError("Thread delivery requires an authenticated proactive identity")
                responses = [await self.sender.send(activity) for activity in activities]
                self.source.responded = True
            else:
                responses = await self.source.send_activities(activities)
        except Exception as error:
            self.send_error = error
            raise
        for activity in activities:
            for entity in activity.entities or []:
                if isinstance(entity, StreamInfo):
                    logger.info(
                        "Activity stream sent: type=%s sequence=%s attachments=%d",
                        entity.stream_type, entity.stream_sequence, len(activity.attachments or []),
                    )
                    if entity.stream_type == "final":
                        self.final_sent = True
        return responses

    def raise_for_send_error(self) -> None:
        if self.send_error is not None:
            raise RuntimeError("The channel cancelled or failed the stream") from self.send_error


def supports_streaming(context: TurnContext) -> bool:
    activity = context.activity
    if activity.delivery_mode == DeliveryModes.expect_replies:
        return False
    channel = activity.channel_id.channel if activity.channel_id else None
    if channel == Channels.ms_teams:
        return not activity.is_agentic_request()
    return channel in (Channels.webchat, Channels.direct_line) or activity.delivery_mode == DeliveryModes.stream


@dataclass
class ProactiveSender:
    adapter: ChannelServiceAdapter
    identity: ClaimsIdentity
    reference: ConversationReference
    audience: str | None
    thread: TeamsThread | None

    @classmethod
    def capture(cls, context: TurnContext) -> "ProactiveSender | None":
        activity = context.activity
        identity = context.identity
        # The SDK rejects anonymous proactive delivery, so local anonymous turns stay attached.
        if (activity.delivery_mode == DeliveryModes.expect_replies or not isinstance(context.adapter, ChannelServiceAdapter)
                or identity is None or identity.allow_anonymous or not identity.get_incoming_audience()
                or not activity.service_url or activity.conversation is None or not activity.conversation.id):
            return None
        audience = context.turn_state.get(ChannelAdapter.OAUTH_SCOPE_KEY)
        return cls(
            context.adapter, identity, activity.get_conversation_reference(),
            audience if isinstance(audience, str) and audience else None, TeamsThread.from_context(context),
        )

    async def send(self, activity: Activity) -> ResourceResponse:
        reference = self.reference
        result: list[ResourceResponse] = []

        # The inbound connector closes when the HTTP turn returns; the SDK proactive
        # turn creates fresh authenticated clients and closes them afterwards.
        async def deliver(context: TurnContext) -> None:
            client = context.services.get(ConnectorClientBase)
            if client is None:
                raise RuntimeError("Proactive delivery requires the Agents SDK connector client")
            activity.apply_conversation_reference(reference)
            activity.id = None
            activity.reply_to_id = None
            if self.thread:
                stream = next((entity for entity in activity.entities or [] if isinstance(entity, StreamInfo)), None)
                if stream:
                    activity.reply_to_id = reference.activity_id
                if not stream or not stream.stream_id:
                    result.append(await self._reply_chain(client, self.thread, activity))
                    return
            result.append(await client.conversations.send_to_conversation(reference.conversation.id, activity))

        await self.adapter.continue_conversation_with_claims(
            self.identity, reference.get_continuation_activity(), deliver, self.audience,
        )
        if not result:
            raise RuntimeError("Proactive delivery did not run")
        return result[0] or ResourceResponse()

    @staticmethod
    async def _reply_chain(client: ConnectorClientBase, thread: TeamsThread, activity: Activity) -> ResourceResponse:
        # The Agents SDK has no reply-chain operation. Reuse its authenticated
        # HTTP session so identity and the complete regional service URL stay intact.
        if not isinstance(client, ConnectorClient):
            raise RuntimeError("Thread delivery requires the Agents SDK HTTP connector")
        path = (
            f"v3/conversations/{quote(thread.conversation_id, safe='')}"
            f"/replyChains/{quote(thread.root_id, safe='')}"
        )
        async with client.client.post(
            path, json=activity.model_dump(by_alias=True, exclude_unset=True, mode="json"),
        ) as response:
            if response.status >= 300:
                logger.error("Activity thread delivery failed: status=%s", response.status)
                response.raise_for_status()
            body = await response.text()
            return ResourceResponse.model_validate_json(body) if body else ResourceResponse()


class ActivityDelivery:
    """One final response owns both the summary and every chart attachment."""

    def __init__(self, context: TurnContext) -> None:
        self.stream_context = StreamContext(context)
        self.context = self.stream_context
        self.stream = StreamingResponse(self.stream_context) if supports_streaming(context) else None
        self.push = ProactiveSender.capture(context)
        self.lock = asyncio.Lock()
        self.detached = False
        self.finished = False
        self.stream_abandoned = False
        self.last_status = "Understanding your chart request..."
        self.last_sent = monotonic()
        if self.stream is not None:
            self.stream.set_generated_by_ai_label(True)
        logger.info(
            "Activity delivery: channel=%s mode=%s streaming=%s push_available=%s threaded=%s",
            context.activity.channel_id, context.activity.delivery_mode, self.stream is not None, self.push is not None,
            self.stream_context.thread is not None,
        )

    def _abandon_stream(self, error: Exception) -> None:
        # Teams 403 (user stop) is consumed by the SDK; anything raised here is a
        # transport failure, so stop streaming and reply with one plain message.
        logger.warning("Activity streaming failed (%s); falling back to a single message", type(error).__name__)
        self.stream = None
        self.stream_abandoned = True

    async def status(self, text: str) -> None:
        async with self.lock:
            self.last_status = text
            if self.finished or self.detached:
                return
            if self.stream is not None:
                try:
                    self.stream.queue_informative_update(text)
                    await self.stream.wait_for_queue()
                except Exception as error:
                    self._abandon_stream(error)
            elif self.stream_abandoned:
                return
            elif self.context.activity.delivery_mode != DeliveryModes.expect_replies:
                await self.context.send_activity(Activity(type="message", text=text, input_hint="ignoringInput"))
            self.last_sent = monotonic()

    async def heartbeat(self, seconds: float) -> None:
        try:
            while True:
                await asyncio.sleep(seconds)
                if self.finished or self.detached:
                    return
                if monotonic() - self.last_sent >= seconds:
                    await self.status(self.last_status)
        except Exception as error:
            logger.warning("Activity keepalive failed (%s); chart work continues", type(error).__name__)

    async def _live_final(self, text: str, attachments: list[Attachment]) -> None:
        if self.stream is not None:
            self.stream_context.raise_for_send_error()
            self.stream.set_attachments(attachments)
            self.stream.queue_text_chunk(text)
            # end_stream() coalesces an undrained text chunk into "final".
            # Deliver the "streaming" content phase before finalizing with cards.
            try:
                await self.stream.wait_for_queue()
            except Exception as error:
                self._abandon_stream(error)
            else:
                self.stream_context.raise_for_send_error()
                await self.stream.end_stream()
                # The SDK treats a Teams 403 as stream cancellation rather than raising.
                if not self.stream_context.final_sent:
                    raise RuntimeError("The channel cancelled the stream before final delivery")
                return
        await self.context.send_activity(Activity(type="message", text=text, attachments=attachments))

    async def finish(
        self, text: str, attachments: list[Attachment], widgets: list[str] | None = None,
    ) -> None:
        async with self.lock:
            if self.finished:
                raise RuntimeError("The Activity response has already been finalized")
            # A failed send may already have reached the channel; never retry the final blindly.
            self.finished = True
            sender = self.push if self.detached else None
            if self.detached:
                if sender is None:
                    raise RuntimeError("Detached Activity response has no proactive sender")
                await sender.send(Activity(type="message", text=text, attachments=attachments))
            else:
                await self._live_final(text, attachments)
            # Widget envelopes must be complete messages, never streamed text fragments.
            for widget in widgets or []:
                activity = Activity(type="message", text=widget, text_format="extendedmarkdown")
                if sender is not None:
                    await sender.send(activity)
                else:
                    await self.context.send_activity(activity)

    async def detach(self) -> bool:
        async with self.lock:
            if self.finished or self.detached or self.push is None:
                return False
            # Serialize handoff with final delivery so nothing targets a closing stream.
            self.detached = True
            try:
                await self._live_final(HANDOVER_TEXT, [])
            except Exception as error:
                logger.warning("Live handoff notice failed (%s); continuing with push delivery", type(error).__name__)
            return True
