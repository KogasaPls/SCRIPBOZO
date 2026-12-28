from scripbozo.Command import Command


class CommandHandler:
    """
    Handles commands sent to the bot.
    """

    @staticmethod
    def try_parse_command(message: str) -> Command | None:
        if not (message.startswith("!")):
            return None

        key: str = message.split(" ")[0][1:]
        try:
            return Command(key)
        except ValueError:
            return None
