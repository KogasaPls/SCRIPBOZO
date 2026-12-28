# SCRIPBOZO

SCRIPBOZO generates Twitch chat replies with a fine-tuned GPT-2 model. See [README.md](README.md) for backend selection, account authorization and Docker mounts.

## Development

- Use Python 3.14+ and uv. For a local CPU environment use `uv sync --locked --extra cpu`. Preserve the selected backend when syncing an existing installation.
- Run `HF_HUB_OFFLINE=1 .venv/bin/python -m unittest discover -s tests` to test without contacting Twitch or downloading model files.
- Run `.venv/bin/ruff check src tests`, `.venv/bin/ruff format --check src tests` and `.venv/bin/pre-commit run --all-files`.
- `.venv/bin/python -m scripbozo` connects to the configured channels and can send chat messages. `--authorize` writes credentials and exits. Keep `.env` and token files private.

## Runtime

- `__main__` reads the environment, `.env` and CLI arguments. `Config` reads the selected TOML file.
- `Bot` extends `twitchio.Client`. `TwitchAuth` validates the bot's identity and chat scopes through TwitchIO and persists refreshed tokens in the existing JSON format. Select the bot user explicitly with `token_for` on both EventSub subscriptions and Helix chat sends.
- `Bot.setup_hook` maps broadcaster IDs to configured names. Offline-only channels use stream events and a Helix status check at startup, after a reconnect and periodically during chat.
- `Bot.event_message` filters messages and dispatches privileged commands. `MessageHandler` strips case-insensitive mentions, keeps per-channel history and enforces sleep, live status and the frequency limit. It serializes inference and model reloads outside the event loop.
- `MessageStack` caches tokens for recent text. `Pipeline` builds a prompt from that history and repeated input, then retries generation until the response passes the output checks or the retry budget runs out.
- `GPT2Tokenizer` uses the local tokenizer when present. `GPT2Model` loads bfloat16 weights on the configured device and normalizes the original checkpoint's invalid padding ID in memory.
