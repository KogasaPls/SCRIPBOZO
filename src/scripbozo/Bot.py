import argparse
import asyncio
import logging
from argparse import Namespace

import twitchio
from twitchio import eventsub

from scripbozo.Command import Command
from scripbozo.CommandHandler import CommandHandler
from scripbozo.Config import Config
from scripbozo.GPT2Model import GPT2Model
from scripbozo.GPT2Tokenizer import GPT2Tokenizer
from scripbozo.MessageHandler import MessageHandler
from scripbozo.util.CustomLogger import CustomLogger
from scripbozo.util.EnvDefault import ArgParser

log: logging.Logger = CustomLogger(__name__).get_logger()


def get_args_from_env() -> argparse.Namespace:
    arg_parser: ArgParser = ArgParser()
    arg_parser.add_argument("--config", envvar="CONFIG", default="config.toml")
    arg_parser.add_argument("--nick", envvar="NICK")
    arg_parser.add_argument("--client_id", envvar="CLIENT_ID")
    arg_parser.add_argument("--client_secret", envvar="CLIENT_SECRET")
    arg_parser.add_argument("--bot_id", envvar="BOT_ID")
    return arg_parser.parse_args()


class Bot(twitchio.Client):
    _config: Config
    message_handler: MessageHandler
    _ignored_users: set[str] = set()
    _privileged_users: set[str] = set()
    args: Namespace = get_args_from_env()
    _channel_id_map: dict[str, str] = {}

    def __init__(self) -> None:
        self._config = Config.from_file(self.args.config)
        self.message_handler = self.create_message_handler()

        for user in self._config.users_ignored():
            self._ignored_users.add(user.lower())

        for user in self._config.users_bots():
            self._ignored_users.add(user.lower())

        for user in self._config.users_privileged():
            self._privileged_users.add(user.lower())

        super().__init__(
            client_id=self.args.client_id,
            client_secret=self.args.client_secret,
            bot_id=self.args.bot_id,
        )

    def create_message_handler(self) -> MessageHandler:
        model: GPT2Model = GPT2Model(self._config.model())
        tokenizer: GPT2Tokenizer = GPT2Tokenizer()
        model.newline_token_id = tokenizer.wrappedTokenizer.encode("\n")
        return MessageHandler(self._config, model, tokenizer)

    async def setup_hook(self) -> None:
        channel_names = [name.lower() for name in self._config.channels().keys()]
        users = await self.fetch_users(logins=channel_names)

        for user in users:
            self._channel_id_map[user.name.lower()] = str(user.id)

        subs: list[eventsub.SubscriptionPayload] = []
        for channel_name, user_id in self._channel_id_map.items():
            subs.append(
                eventsub.ChatMessageSubscription(
                    broadcaster_user_id=user_id,
                    user_id=self.args.bot_id,
                )
            )
            subs.append(
                eventsub.StreamOnlineSubscription(
                    broadcaster_user_id=user_id,
                )
            )
            subs.append(
                eventsub.StreamOfflineSubscription(
                    broadcaster_user_id=user_id,
                )
            )

        for sub in subs:
            await self.subscribe_websocket(sub)

    async def event_ready(self) -> None:
        log.info(f"Logged in as {self.bot_id}")
        await self.update_live_channels()

    async def event_stream_online(self, payload: twitchio.StreamOnline) -> None:
        channel_name: str = payload.broadcaster.name.lower()
        log.info(f"Stream online: {channel_name}")
        self.message_handler.get_channel(channel_name).is_online = True

    async def event_stream_offline(self, payload: twitchio.StreamOffline) -> None:
        channel_name: str = payload.broadcaster.name.lower()
        log.info(f"Stream offline: {channel_name}")
        self.message_handler.get_channel(channel_name).is_online = False

    async def update_live_channels(self) -> None:
        log.info("Updating live channels...")
        channel_logins = [name.lower() for name in self._config.channels().keys()]
        live_channels = [
            s async for s in self.fetch_streams(user_logins=channel_logins, type="live")
        ]

        live_names = {stream.user.name.lower() for stream in live_channels}
        log.info(f"Live channels: {', '.join(live_names)}")

        for channel_name in self._config.channels().keys():
            channel = self.message_handler.get_channel(channel_name.lower())
            channel.is_online = channel_name.lower() in live_names
            log.debug(
                f"Set channel {channel_name} to"
                f" {'online' if channel.is_online else 'offline'}."
            )

    async def event_message(self, payload: twitchio.ChatMessage) -> None:
        if self.should_ignore_message(payload):
            return

        command: Command = CommandHandler.try_parse_command(payload)
        if command is not None:
            await self.handle_command(command, payload)
            return

        await self.message_handler.handle_message(payload)

    async def handle_command(
        self, command: Command, message: twitchio.ChatMessage
    ) -> None:
        if not self.is_sender_privileged(message):
            return

        log.info(f"Command: {command}")

        match command:
            case Command.HELP:
                await message.respond(
                    "Commands: !help, !restart, !sleep, !resume, !quit"
                )
            case Command.RESTART:
                log.info("Restarting...")
                await message.respond("NOOO")
                self.message_handler = self.create_message_handler()
            case Command.SLEEP:
                self.message_handler.ignore_channel(message.broadcaster.name.lower())
                await message.respond("Bedge")
            case Command.RESUME:
                self.message_handler.unignore_channel(message.broadcaster.name.lower())
                await message.respond("Wokege")
            case Command.QUIT | Command.CUM:
                await message.respond("moon2CL")
            case Command.MEDS:
                pass
            case Command.DISCROD:
                await message.respond("Stagg3r DUUR")
            case _:
                pass

    def is_sender_privileged(self, message: twitchio.ChatMessage) -> bool:
        return (
            message.chatter.moderator
            or message.chatter.broadcaster
            or message.chatter.name.lower() in self._privileged_users
        )

    def should_ignore_message(self, message: twitchio.ChatMessage) -> bool:
        nick = self.args.nick.lower()
        return (
            (message.chatter.name.lower() == nick)
            or (not message.text)
            or (message.chatter.name.lower() in self._ignored_users)
            or (message.text.lower().startswith("!chain"))
        )

    def run(self) -> None:
        async def runner() -> None:
            async with self as bot:
                await bot.start()

        try:
            asyncio.run(runner())
        except KeyboardInterrupt:
            log.info("Shutting down due to KeyboardInterrupt")
