import asyncio
import itertools
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import aiohttp
import torch
import twitchio
from twitchio.http import HTTPClient
from twitchio.types_.conduits import WelcomeSession
from twitchio.types_.eventsub import BaseBroadcasterEvent

from scripbozo.Bot import Bot
from scripbozo.Config import Config

BROADCASTER: BaseBroadcasterEvent = {
    "broadcaster_user_id": "42",
    "broadcaster_user_login": "alice",
    "broadcaster_user_name": "Alice",
}
START = "2026-01-01T00:00:00Z"


def welcome_session(session_id: str) -> WelcomeSession:
    return {
        "id": session_id,
        "status": "connected",
        "keepalive_timeout_seconds": 10,
        "connected_at": START,
        "reconnect_url": None,
    }


LIVE_STREAM = {
    "id": "stream",
    "user_id": "42",
    "user_login": "alice",
    "user_name": "Alice",
    "game_id": "",
    "game_name": "",
    "type": "live",
    "title": "stream",
    "tags": [],
    "viewer_count": 1,
    "started_at": START,
    "language": "en",
    "thumbnail_url": "",
    "is_mature": False,
}


class Tokenizer:
    newline_token_id = 10

    def encode(self, text):
        return torch.tensor([[*text.encode(), 10]])

    def decode(self, tokens):
        return bytes(tokens.tolist()).decode()


class Model:
    def generate(self, tokens):
        self.prompt = bytes(tokens[0].tolist()).decode()
        return torch.tensor(list(b"generated reply\n"))


class BotTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "auth.json"
        self.path.write_text('{"auth_token":"user-token","refresh_token":"refresh"}')
        self.config = Config(
            {
                "Twitch": {"auth_json": str(self.path)},
                "Channels": {"Alice": {"offline_only": True}, "bob": {}},
                "Users": {
                    "Bots": ["NightBot"],
                    "Ignored": ["Ignored"],
                    "Privileged": ["Admin"],
                },
            }
        )
        self.bot = Bot(
            self.config, nick="MyBot", client_id="app", client_secret="secret"
        )
        self.addAsyncCleanup(self.bot.close, save_tokens=False)
        self.model = Model()
        self.enterContext(
            patch("scripbozo.GPT2Model.GPT2Model", return_value=self.model)
        )
        self.enterContext(
            patch("scripbozo.GPT2Tokenizer.GPT2Tokenizer", return_value=Tokenizer())
        )
        self.ids = itertools.count()
        self.subscriptions = []
        self.sent = []
        self.live = []
        self.inbox = asyncio.Queue()
        self.inbox.put_nowait(
            aiohttp.WSMessage(
                aiohttp.WSMsgType.TEXT,
                json.dumps(
                    {
                        "metadata": {"message_type": "session_welcome"},
                        "payload": {"session": welcome_session("session")},
                    }
                ),
                None,
            )
        )
        socket = AsyncMock(receive=self.inbox.get)
        self.enterContext(
            patch("aiohttp.ClientSession.ws_connect", AsyncMock(return_value=socket))
        )
        self.enterContext(patch.object(HTTPClient, "request", self.request))

    async def request(self, route):
        if route.path == "oauth2/validate":
            return {
                "client_id": "app",
                "login": "mybot",
                "user_id": "99",
                "expires_in": 14400,
                "scopes": ["user:read:chat", "user:write:chat"],
            }
        if route.path == "users":
            self.assertCountEqual(route.params["login"], ["alice", "bob"])
            return {
                "data": [
                    {
                        "id": uid,
                        "login": login,
                        "display_name": login.title(),
                        "type": "",
                        "broadcaster_type": "",
                        "description": "",
                        "profile_image_url": "",
                        "offline_image_url": "",
                        "created_at": START,
                    }
                    for uid, login in [("42", "alice"), ("43", "bob")]
                ]
            }
        if route.path == "streams":
            return {"data": self.live, "pagination": {}}
        self.assertEqual(route.headers["Authorization"], "Bearer user-token")
        if route.path == "eventsub/subscriptions":
            self.subscriptions.append(route.json)
            return {"data": [{"id": str(len(self.subscriptions))}]}
        if route.path == "chat/messages":
            self.sent.append(route.json)
            return {
                "data": [{"message_id": "sent", "is_sent": True, "drop_reason": None}]
            }
        self.fail(f"Unexpected Twitch endpoint {route.path}")

    async def login(self):
        await self.bot.login(token="app-token", save_tokens=False)

    async def test_chat_uses_bot_user_token_and_stream_events_only_where_needed(self):
        await self.login()
        self.assertCountEqual(
            [(s["type"], s["condition"]) for s in self.subscriptions],
            [
                (
                    "channel.chat.message",
                    {"user_id": "99", "broadcaster_user_id": "42"},
                ),
                (
                    "channel.chat.message",
                    {"user_id": "99", "broadcaster_user_id": "43"},
                ),
                ("stream.online", {"broadcaster_user_id": "42"}),
                ("stream.offline", {"broadcaster_user_id": "42"}),
            ],
        )
        for sub in self.subscriptions:
            self.assertEqual(
                sub["transport"], {"method": "websocket", "session_id": "session"}
            )

    def chat_data(
        self, text, *, user="viewer", user_id="20", badges=(), broadcaster=BROADCASTER
    ):
        return {
            **broadcaster,
            "chatter_user_id": user_id,
            "chatter_user_login": user,
            "chatter_user_name": user.title(),
            "message_id": str(next(self.ids)),
            "message": {
                "text": text,
                "fragments": [{"type": "text", "text": text}],
            },
            "badges": [{"set_id": name, "id": "1", "info": ""} for name in badges],
            "color": "",
            "message_type": "text",
            "cheer": None,
            "reply": None,
            "channel_points_custom_reward_id": None,
            "channel_points_animation_id": None,
            "source_broadcaster_user_id": None,
        }

    def chat(self, text, **options):
        return twitchio.ChatMessage(self.chat_data(text, **options), http=self.bot.http)

    async def test_commands_use_badges_and_configured_logins(self):
        await self.login()
        await self.bot.event_message(self.chat("!help"))
        await self.bot.event_message(self.chat("!help", user="admin"))
        await self.bot.event_message(self.chat("!sleep", badges=["moderator"]))
        await self.bot.event_message(self.chat("!resume", badges=["broadcaster"]))
        self.assertEqual(
            self.sent,
            [
                {"broadcaster_id": "42", "sender_id": "99", "message": text}
                for text in [
                    "Commands: !help, !restart, !sleep, !resume, !quit",
                    "Bedge",
                    "Wokege",
                ]
            ],
        )

    async def test_only_eligible_messages_enter_the_model_and_replies_are_rate_limited(
        self,
    ):
        await self.login()
        for message in [
            self.chat("mybot", user_id="99"),
            self.chat("mybot", user="ignored"),
            self.chat("mybot", user="nightbot"),
            self.chat("!ChAiN mybot"),
            self.chat("!help mybot"),
            self.chat(""),
            self.chat("context"),
        ]:
            await self.bot.event_message(message)
        self.assertEqual(self.sent, [])
        await self.bot.event_message(self.chat("MyBoT hello"))
        await self.bot.event_message(self.chat("second MyBot"))
        self.assertEqual(
            self.sent,
            [{"broadcaster_id": "42", "sender_id": "99", "message": "generated reply"}],
        )
        self.assertEqual(self.model.prompt, "context\n hello\nhello\nhello\nhello\n")

    async def test_offline_only_checks_initial_live_state_and_subsequent_events(self):
        self.live = [LIVE_STREAM]
        await self.login()
        await self.bot.event_message(self.chat("mybot hello"))
        self.assertEqual(self.sent, [])
        await self.bot.event_stream_offline(
            twitchio.StreamOffline({**BROADCASTER, "id": "stream"}, http=self.bot.http)
        )
        await self.bot.event_message(self.chat("mybot hello"))
        self.assertEqual([m["message"] for m in self.sent], ["generated reply"])

    async def test_generated_messages_always_fit_the_helix_length_limit(self):
        await self.login()
        responses = iter([b"A" * 500 + b" B", b"fits in chat"])
        self.model.generate = lambda tokens: torch.tensor(list(next(responses)))
        with patch("scripbozo.Pipeline.roll", return_value=True):
            await self.bot.event_message(self.chat("mybot hello"))
        self.assertEqual([m["message"] for m in self.sent], ["fits in chat"])

    async def test_stream_start_during_inference_suppresses_reply(self):
        import threading

        started = asyncio.Event()
        resume = threading.Event()
        loop = asyncio.get_running_loop()

        def generate(tokens):
            loop.call_soon_threadsafe(started.set)
            resume.wait(timeout=2)
            return torch.tensor(list(b"stale reply"))

        await self.login()
        self.model.generate = generate
        task = asyncio.create_task(self.bot.event_message(self.chat("mybot hello")))
        try:
            await asyncio.wait_for(started.wait(), timeout=1)
            await self.bot.event_stream_online(
                twitchio.StreamOnline(
                    {
                        **BROADCASTER,
                        "id": "stream",
                        "type": "live",
                        "started_at": START,
                    },
                    http=self.bot.http,
                )
            )
        finally:
            resume.set()
            await task
        self.assertEqual(self.sent, [])

    async def test_helix_retry_uses_rotated_token_and_saves_it_before_shutdown(self):
        await self.login()
        attempts = []

        async def expired(route):
            if route.path == "oauth2/token":
                self.assertEqual(route.params["refresh_token"], "refresh")
                return {
                    "access_token": "renewed",
                    "refresh_token": "next",
                    "expires_in": 14400,
                    "scope": ["user:read:chat", "user:write:chat"],
                    "token_type": "bearer",
                }
            self.assertEqual(route.path, "chat/messages")
            attempts.append(route.headers["Authorization"])
            if len(attempts) == 1:
                raise twitchio.HTTPException(status=401, extra="Invalid OAuth token")
            return {"data": [{"message_id": "reply", "is_sent": True}]}

        with patch.object(HTTPClient, "request", side_effect=expired):
            await self.bot.event_message(self.chat("!help", user="admin"))
            await asyncio.sleep(0)
        self.assertEqual(attempts, ["Bearer user-token", "Bearer renewed"])
        credentials = json.loads(self.path.read_text())
        self.assertEqual(credentials["auth_token"], "renewed")
        self.assertEqual(credentials["refresh_token"], "next")

    async def test_restart_preserves_offline_status_and_sleep(self):
        await self.login()
        await self.bot.event_message(self.chat("!sleep", user="admin"))
        await self.bot.event_message(self.chat("!restart", user="admin"))
        await self.bot.event_message(self.chat("mybot sleepy"))
        await self.bot.event_message(self.chat("!resume", user="admin"))
        await self.bot.event_message(self.chat("mybot awake"))
        self.assertEqual(
            [message["message"] for message in self.sent],
            ["Bedge", "NOOO", "Wokege", "generated reply"],
        )

    async def test_mirrored_shared_chat_does_not_trigger_a_second_command(self):
        await self.login()
        message = self.chat("!sleep", user="admin")
        message.source_broadcaster = twitchio.PartialUser(
            "43", "bob", http=self.bot.http
        )
        await self.bot.event_message(message)
        self.assertEqual(self.sent, [])

    async def test_redelivered_websocket_notification_runs_command_once(self):
        await self.login()
        done = asyncio.Event()

        async def send(route):
            reply = await self.request(route)
            if route.json["message"] == "Wokege":
                done.set()
            return reply

        sleep = self.chat_data("!sleep", user="admin")
        with patch.object(HTTPClient, "request", side_effect=send):
            for chat in [sleep, sleep, self.chat_data("!resume", user="admin")]:
                event = {
                    "metadata": {
                        "message_type": "notification",
                        "message_id": f"notification-{chat['message_id']}",
                        "message_timestamp": START,
                        "subscription_type": "channel.chat.message",
                        "subscription_version": "1",
                    },
                    "payload": {"event": chat, "subscription": self.subscriptions[2]},
                }
                self.inbox.put_nowait(
                    aiohttp.WSMessage(aiohttp.WSMsgType.TEXT, json.dumps(event), None)
                )
            await asyncio.wait_for(done.wait(), timeout=1)
        self.assertEqual([m["message"] for m in self.sent], ["Bedge", "Wokege"])

    async def test_removed_bot_token_never_falls_back_to_app_credentials(self):
        await self.login()
        await self.bot.remove_token("99")
        with self.assertLogs("scripbozo.Bot", level="ERROR"):
            await self.bot.event_message(self.chat("!help", user="admin"))
        self.assertEqual(self.sent, [])

    async def test_event_errors_do_not_log_credentials_from_oauth_request_urls(self):
        error = twitchio.HTTPException(
            "Request oauth2/token?client_secret=private&refresh_token=private failed",
            status=400,
            extra="Invalid refresh token",
        )
        payload = twitchio.EventErrorPayload(
            error=error, listener=self.bot.event_message, original=None
        )
        with self.assertLogs(level="ERROR") as logs:
            await self.bot.event_error(payload)
        self.assertIn("400", " ".join(logs.output))
        self.assertNotIn("private", " ".join(logs.output))

    async def test_revoked_chat_only_disables_the_affected_channel(self):
        await self.login()
        revoked = twitchio.SubscriptionRevoked(
            {
                "type": "channel.chat.message",
                "status": "chat_user_banned",
                "condition": {"broadcaster_user_id": "42", "user_id": "99"},
                "id": "3",
                "version": "1",
                "cost": 0,
                "created_at": START,
                "transport": {"method": "websocket", "session_id": "session"},
            }
        )
        with self.assertLogs("scripbozo.Bot", level="WARNING") as logs:
            await self.bot.event_subscription_revoked(revoked)
        self.assertIn("chat_user_banned", " ".join(logs.output))
        await self.bot.event_message(self.chat("!help", user="admin"))
        self.assertEqual(self.sent, [])
        self.assertEqual(self.bot.channels, {"43": "bob"})

    async def test_delayed_first_welcome_keeps_the_startup_stream_snapshot(self):
        release = asyncio.Event()
        finished = asyncio.Event()
        welcome = self.bot.event_websocket_welcome

        async def delayed(payload):
            await release.wait()
            await welcome(payload)
            finished.set()

        with patch.object(self.bot, "event_websocket_welcome", delayed):
            await self.login()
            release.set()
            await asyncio.wait_for(finished.wait(), timeout=1)
        self.assertIs(self.bot.message_handler.get_channel("Alice").is_online, False)

    async def test_stream_status_is_rechecked_when_the_websocket_reconnects(self):
        await self.login()
        self.live = [LIVE_STREAM]
        self.bot.dispatch(
            "websocket_welcome",
            twitchio.WebsocketWelcome(welcome_session("new")),
        )
        await asyncio.sleep(0)
        await self.bot.event_message(self.chat("mybot hello"))
        self.assertEqual(self.sent, [])

    async def test_missing_stream_events_use_shorter_helix_polling(self):
        async def limited(route):
            if (
                route.path == "eventsub/subscriptions"
                and route.json["type"] == "stream.online"
            ):
                raise twitchio.HTTPException(
                    status=429, extra="Maximum subscription cost exceeded"
                )
            return await self.request(route)

        with (
            patch.object(HTTPClient, "request", side_effect=limited),
            patch("scripbozo.Bot.monotonic", return_value=100) as clock,
            self.assertLogs("scripbozo.Bot", level="WARNING"),
        ):
            await self.login()
            self.live = [LIVE_STREAM]
            clock.return_value += 31
            await self.bot.event_message(self.chat("mybot hello"))
            self.assertEqual(self.sent, [])
            self.live = []
            clock.return_value += 31
            await self.bot.event_message(self.chat("mybot hello"))
        self.assertEqual([m["message"] for m in self.sent], ["generated reply"])

    async def test_one_denied_chat_does_not_disable_other_channels(self):
        async def restricted(route):
            if (
                route.path == "eventsub/subscriptions"
                and route.json["condition"]["broadcaster_user_id"] == "43"
            ):
                raise twitchio.HTTPException(status=403, extra="Forbidden")
            return await self.request(route)

        with (
            patch.object(HTTPClient, "request", side_effect=restricted),
            self.assertLogs("scripbozo.Bot", level="WARNING") as warnings,
        ):
            await self.login()
        self.assertIn("bob", " ".join(warnings.output))
        await self.bot.event_message(self.chat("MyBot hello"))
        self.assertEqual([m["message"] for m in self.sent], ["generated reply"])

    async def test_unknown_stream_status_only_blocks_restricted_channels(self):
        async def unavailable(route):
            if route.path == "streams":
                raise twitchio.HTTPException(status=503, extra="Service unavailable")
            return await self.request(route)

        bob = {
            "broadcaster_user_id": "43",
            "broadcaster_user_login": "bob",
            "broadcaster_user_name": "Bob",
        }
        with (
            patch.object(HTTPClient, "request", side_effect=unavailable),
            self.assertLogs("scripbozo.Bot", level="WARNING"),
        ):
            await self.login()
            await self.bot.event_message(self.chat("MyBot hello"))
            await self.bot.event_message(self.chat("MyBot hello", broadcaster=bob))
        self.assertEqual([m["broadcaster_id"] for m in self.sent], ["43"])
