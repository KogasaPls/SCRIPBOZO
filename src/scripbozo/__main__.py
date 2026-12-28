import argparse
import asyncio
import importlib.util
import os
from pathlib import Path

import dotenv
import twitchio
from aiohttp import ClientError

from scripbozo.Config import Config
from scripbozo.TwitchAuth import AuthError, TwitchAuth


def main() -> None:
    dotenv.load_dotenv(".env")
    parser = argparse.ArgumentParser(description="Run the SCRIPBOZO Twitch chatbot.")
    parser.add_argument("--config", default=os.getenv("CONFIG", "config.toml"))
    for option in ("nick", "client_id", "client_secret"):
        default = os.getenv(option.upper())
        parser.add_argument(f"--{option}", default=default, required=not default)
    parser.add_argument(
        "--authorize", action="store_true", help="authorize the bot account and exit"
    )
    args = parser.parse_args()
    config = Config.from_file(args.config)
    try:
        if args.authorize:
            auth = TwitchAuth(Path(config.twitch_auth_json()), args.nick)
            asyncio.run(auth.authorize(args.client_id, args.client_secret))
            return

        if importlib.util.find_spec("torch") is None:
            parser.error(
                "Choose a PyTorch backend. Run uv sync --locked --extra cpu "
                "or see README.md for XPU and ROCm."
            )

        from scripbozo.Bot import Bot

        bot = Bot(
            config,
            nick=args.nick,
            client_id=args.client_id,
            client_secret=args.client_secret,
        )
        bot.run(with_adapter=False, save_tokens=False)
    except AuthError as error:
        parser.exit(1, f"{error}\n")
    except twitchio.HTTPException as error:
        # OAuth request URLs may contain credentials.
        parser.exit(1, f"Twitch request failed (HTTP {error.status}).\n")
    except ClientError as error:
        parser.exit(1, f"Twitch connection failed ({type(error).__name__}).\n")


if __name__ == "__main__":
    main()
