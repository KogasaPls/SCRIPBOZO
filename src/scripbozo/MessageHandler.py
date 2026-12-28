import asyncio
import re

from scripbozo.Channel import Channel
from scripbozo.Config import Config
from scripbozo.interfaces.LanguageModel import LanguageModel
from scripbozo.interfaces.Tokenizer import Tokenizer
from scripbozo.Pipeline import Pipeline


class MessageHandler:
    """Track channel history and generate replies to mentions."""

    def __init__(self, config: Config, nick: str) -> None:
        self._config = config
        self._mention = re.compile(re.escape(nick), re.IGNORECASE)
        self.model: LanguageModel
        self.tokenizer: Tokenizer
        self.channels: dict[str, Channel] = {}
        self.ignored_channels: set[str] = set()
        self._generation_lock = asyncio.Lock()

    def _load_model(self) -> tuple[LanguageModel, Tokenizer]:
        from scripbozo.GPT2Model import GPT2Model
        from scripbozo.GPT2Tokenizer import GPT2Tokenizer

        config = self._config.model()
        tokenizer = GPT2Tokenizer(config.path())
        model = GPT2Model(config)
        model.newline_token_id = tokenizer.newline_token_id
        return model, tokenizer

    async def reload_model(self) -> None:
        async with self._generation_lock:
            self.model, self.tokenizer = await asyncio.to_thread(self._load_model)

    def should_reply(self, channel: Channel) -> bool:
        return (
            channel.name not in self.ignored_channels
            and (not channel.is_offline_only() or channel.is_online is False)
            and not channel.frequencyLimit.is_rate_limited()
        )

    def ignore_channel(self, channel_name: str) -> None:
        self.ignored_channels.add(channel_name)

    def unignore_channel(self, channel_name: str) -> None:
        self.ignored_channels.discard(channel_name)

    def get_channel(self, channel_name: str) -> Channel:
        if channel_name not in self.channels:
            self.channels[channel_name] = Channel(self._config, channel_name)
        return self.channels[channel_name]

    async def handle_message(self, channel_name: str, text: str) -> str | None:
        channel = self.get_channel(channel_name)
        cleaned, mentions = self._mention.subn("", text)
        channel.add_message(cleaned)
        if not mentions or not self.should_reply(channel):
            return None

        # Only one inference at a time. Stream events and commands can still run.
        async with self._generation_lock:
            if not self.should_reply(channel):
                return None
            pipeline = Pipeline(self._config, self.model, self.tokenizer, channel)
            response = await pipeline.reply(cleaned)
            if not self.should_reply(channel):
                return None
            await channel.frequencyLimit.tick()
            channel.volumeLimit.tick()
            return response
