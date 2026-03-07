import twitchio

from scripbozo.Command import Command


class CommandHandler:
    """
    Handles commands sent to the bot.
    """

    @staticmethod
    def try_parse_command(message: twitchio.ChatMessage) -> Command | None:
        if not (message.text.startswith("!")):
            return None

        key: str = message.text.split(" ")[0][1:]
        try:
            return Command(key)
        except ValueError:
            return None
