import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import twitchio
from twitchio.http import HTTPClient

from scripbozo.TwitchAuth import TwitchAuth


class TwitchAuthTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "auth.json"
        self.auth = TwitchAuth(self.path, "MyBot")
        self.client = twitchio.Client(client_id="app", client_secret="secret")
        self.addAsyncCleanup(self.client.close, save_tokens=False)
        self.identity = {
            "client_id": "app",
            "login": "mybot",
            "user_id": "99",
            "expires_in": 14400,
            "scopes": ["user:read:chat", "user:write:chat"],
        }

    async def test_expired_legacy_file_rotates_both_tokens_before_startup(self):
        self.path.write_text(
            '{"auth_token":"expired", "refresh_token":"old", "creation_time":1, "expires_in":1}'
        )

        async def respond(http, route):
            if route.path == "oauth2/validate":
                if route.headers["Authorization"] == "OAuth expired":
                    raise twitchio.HTTPException(
                        status=401, extra="Invalid access token"
                    )
                self.assertEqual(route.headers["Authorization"], "OAuth fresh")
                return self.identity
            self.assertEqual(route.path, "oauth2/token")
            self.assertEqual(route.params["refresh_token"], "old")
            return {
                "access_token": "fresh",
                "refresh_token": "rotated",
                "expires_in": 14400,
                "scope": self.identity["scopes"],
                "token_type": "bearer",
            }

        with patch.object(HTTPClient, "request", respond):
            self.assertEqual(await self.auth.load(self.client), "99")
        data = json.loads(self.path.read_text())
        self.assertEqual(data["auth_token"], "fresh")
        self.assertEqual(data["refresh_token"], "rotated")
        self.assertEqual(data["expires_in"], 14400)
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)

    async def test_environment_fallback_needs_only_token_pair(self):
        async def respond(http, route):
            self.assertEqual(route.headers["Authorization"], "OAuth access")
            return self.identity

        with (
            patch.dict(
                os.environ,
                {
                    "TWITCH_AUTH_TOKEN": "oauth:access",
                    "TWITCH_AUTH_REFRESH_TOKEN": "refresh",
                },
                clear=True,
            ),
            patch.object(HTTPClient, "request", respond),
        ):
            self.assertEqual(await self.auth.load(self.client), "99")
        self.assertFalse(self.path.exists())

    def test_invalid_token_files_never_fall_back_to_a_different_account(self):
        with patch.dict(
            os.environ,
            {"TWITCH_AUTH_TOKEN": "other", "TWITCH_AUTH_REFRESH_TOKEN": "other"},
        ):
            for contents in [
                "{",
                "[]",
                "null",
                '{"auth_token":123}',
                '{"auth_token":"oauth:","refresh_token":"refresh"}',
            ]:
                self.path.write_text(contents)
                with self.subTest(contents=contents), self.assertRaises(ValueError):
                    self.auth.read()
                self.assertEqual(self.path.read_text(), contents)

    async def test_wrong_account_client_and_irc_scopes_are_rejected(self):
        original = '{"auth_token":"access", "refresh_token":"refresh"}'
        self.path.write_text(original)
        for change, reason in [
            ({"login": "someone"}, "NICK"),
            ({"client_id": "different"}, "CLIENT_ID"),
            ({"user_id": None, "login": None}, "user token"),
            ({"scopes": ["chat:read", "chat:edit"]}, "user:read:chat"),
            ({"scopes": ["user:read:chat"]}, "user:write:chat"),
        ]:
            with (
                self.subTest(change=change),
                patch.object(
                    HTTPClient, "request", return_value=self.identity | change
                ),
                self.assertRaisesRegex(ValueError, reason),
            ):
                await self.auth.load(self.client)
        self.assertEqual(self.path.read_text(), original)

    async def test_failed_refresh_does_not_expose_or_overwrite_tokens(self):
        original = '{"auth_token":"private-token", "refresh_token":"private-refresh"}'
        self.path.write_text(original)
        with (
            patch.object(
                HTTPClient,
                "request",
                side_effect=twitchio.HTTPException(status=401, extra="unauthorized"),
            ),
            self.assertRaisesRegex(ValueError, "authorize") as failure,
        ):
            await self.auth.load(self.client)
        self.assertNotIn("private", str(failure.exception))
        self.assertEqual(self.path.read_text(), original)

    async def test_authorization_requests_chat_scopes_and_checks_state_before_exchange(
        self,
    ):
        output = io.StringIO()

        def user_consent(prompt):
            url = next(
                word
                for word in output.getvalue().split()
                if word.startswith("https://")
            )
            params = parse_qs(urlsplit(url).query)
            self.assertEqual(params["client_id"], ["app"])
            self.assertEqual(
                set(params["scope"][0].split()), {"user:read:chat", "user:write:chat"}
            )
            self.assertEqual(params["response_type"], ["code"])
            return (
                f"{params['redirect_uri'][0]}?code=test-code&state={params['state'][0]}"
            )

        async def exchange(http, route):
            if route.path == "oauth2/validate":
                return self.identity
            self.assertEqual(route.params["code"], "test-code")
            self.assertEqual(route.params["grant_type"], "authorization_code")
            return {
                "access_token": "new-access",
                "refresh_token": "new-refresh",
                "scope": self.identity["scopes"],
                "expires_in": 14400,
                "token_type": "bearer",
            }

        with (
            patch("sys.stdout", output),
            patch("getpass.getpass", user_consent),
            patch.object(HTTPClient, "request", exchange),
        ):
            await self.auth.authorize("app", "secret")
        self.assertEqual(self.auth.read(), ("new-access", "new-refresh"))
        self.assertNotIn("secret", output.getvalue())
        self.assertNotIn("new-access", output.getvalue())

        with (
            patch("sys.stdout", io.StringIO()),
            patch(
                "getpass.getpass",
                return_value="http://localhost:4343/oauth/callback?code=wrong&state=mismatch",
            ),
            patch.object(
                HTTPClient,
                "request",
                side_effect=AssertionError("sent mismatched code"),
            ),
            self.assertRaisesRegex(ValueError, "state"),
        ):
            await self.auth.authorize("app", "secret")
        self.assertEqual(self.auth.read(), ("new-access", "new-refresh"))

    def test_single_file_mount_can_still_persist_rotated_credentials(self):
        import errno

        self.path.write_text('{"auth_token":"old","refresh_token":"refresh"}')
        with patch(
            "os.replace", side_effect=OSError(errno.EBUSY, "Device or resource busy")
        ):
            self.auth.save("new", "rotated", 6000)
        self.assertEqual(self.auth.read(), ("new", "rotated"))
