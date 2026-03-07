# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

SCRIPBOZO is a Twitch chatbot that uses a fine-tuned GPT-2 model (trained on MOONMOON's chat logs) to generate responses. It connects to Twitch channels via TwitchIO and replies when mentioned by name.

## Build & Run

- **Package manager:** [uv](https://github.com/astral-sh/uv)
- **Python version:** 3.14+
- **Install dependencies:** `uv sync` (or `uv sync --extra rocm` / `uv sync --extra xpu` for GPU-specific PyTorch)
- **Run the bot:** `python -m scripbozo` (requires `.env` with NICK, CLIENT_ID, CLIENT_SECRET, BOT_ID; tokens managed by TwitchIO via OAuth flow)
- **Lint/format:** `ruff check --fix . && ruff format .`
- **Pre-commit hooks:** `pre-commit run --all-files` (ruff lint+format, trailing whitespace, etc.)
- **Docker build:** `docker build .` (uses xpu extra by default)

## Architecture

The bot is structured as a pipeline: Twitch message -> tokenize -> GPT-2 generate -> validate -> reply.

**Core flow:**
- `Bot` (extends `twitchio.Client`) — entry point, subscribes to EventSub (chat messages, stream online/offline), handles event routing and privileged command dispatch
- `MessageHandler` — decides whether to reply (checks mentions, rate limits, channel online status), delegates to `Pipeline`
- `Pipeline` — builds token input from channel history + duplicated message prompt, calls model, validates output with probabilistic quality checks
- `Channel` — per-channel state: message history (`MessageStack`), rate limiters (`FrequencyLimiter`, `VolumeLimiter`), online/offline status

**Model layer:**
- `GPT2Model` implements `LanguageModel` interface — wraps HuggingFace `GPT2LMHeadModel`, loads from local `model/` directory, runs on configured CUDA device in bfloat16
- `GPT2Tokenizer` implements `Tokenizer` interface — wraps HuggingFace GPT-2 tokenizer
- `MessageStack` — maintains a sliding window of tokenized chat messages as channel context
- `TensorBuilder` — fluent builder for concatenating/trimming token tensors

**Configuration:**
- `config.toml` — model params, channel list (with per-channel settings like `offline_only`), user lists (bots, ignored, privileged)
- `.env` — NICK, CLIENT_ID, CLIENT_SECRET, BOT_ID (loaded via `EnvDefault` argparse action)
- Token management handled by TwitchIO 3.x (auto-saves to `.tio.tokens.json`); authorize via `http://localhost:4343/oauth`

**Interfaces** (`src/scripbozo/interfaces/`): `LanguageModel`, `Tokenizer`, `RateLimiter` — abstract base classes using ABCMeta.

## Key Details

- The bot only replies when its NICK is mentioned in a message (case-insensitive)
- Self-mentions are stripped from input before tokenization (`StringUtils.remove_self_mentions`)
- Output validation in `Pipeline.is_output_valid` uses probabilistic rolls — short/long/@ messages have a chance of being accepted or rejected
- Per-channel rate limiting: `FrequencyLimiter` (time-based, default 30s) and `VolumeLimiter` (message-count-based, default 50 messages)
- Commands (`!help`, `!restart`, `!sleep`, `!resume`, etc.) are only available to mods, broadcasters, and privileged users
