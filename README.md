# SCRIPBOZO

SCRIPBOZO replies to mentions in Twitch chat using [GPT-2 trained on MOONMOON's chat logs](https://huggingface.co/Kogasa/SCRIPBOZO).

## Install

Use [uv](https://docs.astral.sh/uv/) with Python 3.14 or newer. Choose one PyTorch backend and set `cuda_device` under `[Model]` in `config.toml`.

| Backend | Install from the lockfile | `cuda_device` |
| --- | --- | --- |
| AMD ROCm | `uvx uv@0.13.17 sync --locked --extra rocm --python 3.14` | `"cuda:0"` |
| Intel XPU | `uv sync --locked --extra xpu` | `"xpu:0"` |
| CPU | `uv sync --locked --extra cpu` | `"cpu"` |

The ROCm command uses a temporary version of uv because [uv 0.14.0 rejects a console script in AMD's SDK wheel](https://github.com/ROCm/TheRock/issues/10863). Keep the same extra when syncing again. Plain `uv sync` omits PyTorch.

Place the checkpoint and tokenizer in `model/` or set `[Model].model_path`. For offline startup include `tokenizer.json` or both `vocab.json` and `merges.txt`. With weights alone the bot looks up the standard `gpt2` tokenizer.

## Authorize the bot

TwitchIO 3 reads chat over EventSub WebSockets and sends messages through Helix. Both use the **bot account's user token**. The bot needs `user:read:chat` and `user:write:chat`. [Twitch's IRC migration guide](https://dev.twitch.tv/docs/chat/irc-migration/) explains why this flow works without each broadcaster granting access or making the bot a moderator. Channel chat restrictions still apply.

Set the bot's Twitch login and the credentials of your confidential Twitch application in the environment or a local `.env` file.

```dotenv
NICK=your_bot_login
CLIENT_ID=your_app_client_id
CLIENT_SECRET=your_app_client_secret
```

If your existing `twitch_auth.json` has both scopes, keep it. An IRC-only token with `chat:read` and `chat:edit` needs a new grant. Refreshing it preserves the old scopes.

1. Add `http://localhost:4343/oauth/callback` to your application's OAuth redirect URLs in the [Twitch developer console](https://dev.twitch.tv/console/apps).
2. Run `.venv/bin/python -m scripbozo --authorize` and open the printed link while signed in as the bot.
3. After approval, paste the complete redirect URL from the address bar into the terminal prompt. A localhost connection error is expected because the command starts no web server. Keep the URL private.

The command verifies the account, application and scopes, writes the token pair to `[Twitch].auth_json` (default `twitch_auth.json`), then exits. Keep this file private and writable so the bot can save rotated tokens. If the file is absent, the bot also accepts `TWITCH_AUTH_TOKEN` and `TWITCH_AUTH_REFRESH_TOKEN` together.

## Run

Review the `[Channels.<login>]` entries and `[Users]` lists before connecting. Set `offline_only = true` to allow generated replies only when the channel is known to be offline. Moderators, broadcasters and users listed in `Privileged` can use `!help`, `!sleep`, `!resume` and `!restart`.

```sh
.venv/bin/python -m scripbozo
```

The `.venv/bin/SCRIPBOZO` entry point accepts the same options. Use `--config PATH` or set `CONFIG` to select a different TOML file. Relative paths resolve from the working directory.

The Dockerfile builds the Intel XPU variant. Supply the environment, GPU device, configuration and model at runtime. The working directory is `/app`. Mount a writable directory for the token file and point `[Twitch].auth_json` into it so refreshes survive container replacement.

## Test offline

With any backend installed, run `HF_HUB_OFFLINE=1 .venv/bin/python -m unittest discover -s tests`. The suite uses simulated Twitch traffic and a temporary GPT-2 checkpoint. It needs no Twitch credentials or trained model.
