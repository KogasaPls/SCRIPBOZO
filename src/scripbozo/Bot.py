import asyncio
import logging
from collections import OrderedDict
from pathlib import Path
from time import monotonic

import twitchio
from aiohttp import ClientError
from twitchio import eventsub

from scripbozo.Command import Command
from scripbozo.CommandHandler import CommandHandler
from scripbozo.Config import Config
from scripbozo.MessageHandler import MessageHandler
from scripbozo.TwitchAuth import TwitchAuth
from scripbozo.util.CustomLogger import CustomLogger

log: logging.Logger = CustomLogger(__name__).get_logger()


class Bot(twitchio.Client):
    def __init__(
        self, config: Config, *, nick: str, client_id: str, client_secret: str
    ) -> None:
        super().__init__(client_id=client_id, client_secret=client_secret)
        self._config = config
        self.auth = TwitchAuth(Path(config.twitch_auth_json()), nick)
        self.chat_user_id = ""
        self.message_handler = MessageHandler(config, nick)
        self.channels: dict[str, str] = {}
        self.offline_only: set[str] = set()
        self._websocket_id: str | None = None
        self._next_stream_check = 0.0
        self._stream_check_interval = 600
        self._stream_lock = asyncio.Lock()
        self._recent_messages: OrderedDict[str, None] = OrderedDict()
        self._privileged_users = {user.lower() for user in config.users_privileged()}
        self._ignored_users = {
            user.lower()
            for user in (*config.users_bots(), *config.users_ignored(), nick)
        }

    async def load_tokens(self, path: str | None = None, /) -> None:
        self.chat_user_id = await self.auth.load(self)

    async def event_token_refreshed(
        self, payload: twitchio.TokenRefreshedPayload
    ) -> None:
        if payload.user_id == self.chat_user_id:
            self.auth.save(payload.token, payload.refresh_token, payload.expires_in)

    async def event_error(self, payload: twitchio.EventErrorPayload) -> None:
        # OAuth failures can include credentials in the request URL.
        error = payload.error
        listener = getattr(payload.listener, "__name__", "event listener")
        if isinstance(error, twitchio.HTTPException):
            log.error("Twitch request failed in %s (HTTP %s)", listener, error.status)
        elif isinstance(error, ClientError):
            log.error(
                "Twitch request failed in %s (%s)", listener, type(error).__name__
            )
        else:
            await super().event_error(payload)

    async def setup_hook(self) -> None:
        # Keep the configured key (including case) for channel-specific settings.
        names = {name.lower(): name for name in self._config.channels()}
        if not names:
            raise ValueError("No Twitch channels configured.")
        users = await self.fetch_users(logins=list(names))
        for user in users:
            if not user.name:
                continue
            name = names.pop(user.name.lower())
            self.channels[user.id] = name
            if self._config.channel(name).offline_only():
                self.offline_only.add(user.id)
        if names:
            log.warning("Unknown Twitch channels: %s", ", ".join(names))
        if not self.channels:
            raise ValueError("No configured Twitch channels were found.")

        await self.message_handler.reload_model()
        for user_id in self.offline_only.copy():
            for subscription in (
                eventsub.StreamOnlineSubscription,
                eventsub.StreamOfflineSubscription,
            ):
                if not await self._subscribe(subscription(broadcaster_user_id=user_id)):
                    # Stream subscriptions can exceed Twitch's WebSocket cost limit.
                    self._stream_check_interval = 30

        await self.update_live_channels_if_needed()
        for user_id in list(self.channels):
            chat = eventsub.ChatMessageSubscription(
                broadcaster_user_id=user_id, user_id=self.chat_user_id
            )
            if not await self._subscribe(chat):
                self.channels.pop(user_id, None)
                self.offline_only.discard(user_id)
        if not self.channels:
            raise RuntimeError("No Twitch chat subscriptions succeeded.")

    async def _subscribe(self, subscription: eventsub.SubscriptionPayload) -> bool:
        try:
            result = await self.subscribe_websocket(
                subscription, token_for=self.chat_user_id
            )
        except twitchio.HTTPException as error:
            if error.status not in (403, 429):
                raise
            reason = f"HTTP {error.status}"
        else:
            if result:
                return True
            reason = "subscription already exists"
        user_id = subscription.condition["broadcaster_user_id"]
        name = self.channels.get(user_id, user_id)
        log.warning(
            "Cannot subscribe to %s for #%s (%s)", subscription.type, name, reason
        )
        return False

    async def event_ready(self) -> None:
        log.info("Logged in as %s", self.auth.nick)

    async def event_subscription_revoked(
        self, payload: twitchio.SubscriptionRevoked
    ) -> None:
        user_id = payload.raw["condition"]["broadcaster_user_id"]
        name = self.channels.get(user_id)
        log.warning(
            "Twitch revoked %s for #%s (%s)",
            payload.type,
            name or user_id,
            payload.status.value,
        )
        if payload.type == "channel.chat.message":
            self.channels.pop(user_id, None)
            self.offline_only.discard(user_id)
        elif name and user_id in self.offline_only:
            self._stream_check_interval = 30
            self._next_stream_check = 0.0
            self.message_handler.get_channel(name).is_online = None

    async def event_websocket_welcome(self, payload: twitchio.WebsocketWelcome) -> None:
        previous = self._websocket_id
        self._websocket_id = payload.id
        # The initial welcome can run after setup_hook has fetched live status.
        if previous is None or previous == payload.id:
            return

        # Twitch does not replay events missed while disconnected.
        async with self._stream_lock:
            self._next_stream_check = 0.0
            for user_id in self.offline_only:
                channel = self.message_handler.get_channel(self.channels[user_id])
                channel.is_online = None

    async def event_stream_online(self, payload: twitchio.StreamOnline) -> None:
        async with self._stream_lock:
            if name := self.channels.get(payload.broadcaster.id):
                self.message_handler.get_channel(name).is_online = True

    async def event_stream_offline(self, payload: twitchio.StreamOffline) -> None:
        async with self._stream_lock:
            if name := self.channels.get(payload.broadcaster.id):
                self.message_handler.get_channel(name).is_online = False

    async def update_live_channels_if_needed(self) -> None:
        if not self.offline_only or monotonic() < self._next_stream_check:
            return
        async with self._stream_lock:
            if monotonic() < self._next_stream_check:
                return
            try:
                streams = self.fetch_streams(
                    user_ids=list(self.offline_only), type="live"
                )
                live = {stream.user.id async for stream in streams}
            except (twitchio.HTTPException, ClientError, OSError) as error:
                log.warning(
                    "Unable to check live channels (%s), retrying in 30s",
                    type(error).__name__,
                )
                live = None
            for user_id in self.offline_only:
                channel = self.message_handler.get_channel(self.channels[user_id])
                channel.is_online = None if live is None else user_id in live
            delay = 30 if live is None else self._stream_check_interval
            self._next_stream_check = monotonic() + delay

    async def event_message(self, message: twitchio.ChatMessage) -> None:
        chatter = message.chatter
        channel = self.channels.get(message.broadcaster.id)
        if (
            not channel
            or not message.text
            or not chatter.name
            or message.source_broadcaster is not None
            or chatter.id == self.chat_user_id
            or chatter.name.lower() in self._ignored_users
            or message.text.lower().startswith("!chain")
            or message.id in self._recent_messages
        ):
            return

        # EventSub may redeliver a notification, including privileged commands.
        self._recent_messages[message.id] = None
        if len(self._recent_messages) > 1024:
            self._recent_messages.popitem(last=False)

        command = CommandHandler.try_parse_command(message.text)
        if command is not None:
            if not (
                chatter.moderator
                or chatter.broadcaster
                or chatter.name.lower() in self._privileged_users
            ):
                return
            response = self.handle_command(command, channel)
        else:
            if message.broadcaster.id in self.offline_only:
                await self.update_live_channels_if_needed()
            response = await self.message_handler.handle_message(channel, message.text)

        if response and message.broadcaster.id in self.channels:
            # TwitchIO also falls back to the app token if a managed token is lost.
            if self.chat_user_id not in self.tokens:
                log.error("Bot token unavailable. Run with --authorize and restart.")
                return
            await message.broadcaster.send_message(
                response, sender=self.chat_user_id, token_for=self.chat_user_id
            )
            if command is None:
                log.info("(#%s) Replied to %s: %s", channel, chatter.name, response)
            if command is Command.RESTART:
                await self.message_handler.reload_model()

    def handle_command(self, command: Command, channel: str) -> str | None:
        log.info("Command in #%s: %s", channel, command)
        match command:
            case Command.HELP:
                return "Commands: !help, !restart, !sleep, !resume, !quit"
            case Command.RESTART:
                return "NOOO"
            case Command.SLEEP:
                self.message_handler.ignore_channel(channel)
                return "Bedge"
            case Command.RESUME:
                self.message_handler.unignore_channel(channel)
                return "Wokege"
            case Command.QUIT | Command.CUM:
                return "moon2CL"
            case Command.DISCROD:
                return "Stagg3r DUUR"
            case _:
                return None
