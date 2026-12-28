import io
import os
import tempfile
import unittest
from contextlib import chdir, redirect_stderr
from pathlib import Path
from unittest.mock import patch

from twitchio.http import HTTPClient

from scripbozo.__main__ import main


class CliTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(chdir(directory))
        self.enterContext(patch.dict(os.environ, {}, clear=True))
        self.enterContext(patch("sys.argv", ["SCRIPBOZO", "--nick", "MyBot"]))
        Path(".env").write_text(
            "CONFIG=bot.toml\nNICK=other\nCLIENT_ID=app\nCLIENT_SECRET=private\n"
        )
        Path("bot.toml").write_text('[Twitch]\nauth_json = "auth.json"\n')
        Path("auth.json").write_text('{"auth_token":"token","refresh_token":"refresh"}')

    def test_irc_only_grant_stops_before_model_or_chat_startup(self):
        async def request(http, route):
            if route.path == "oauth2/token":
                self.assertEqual(route.params["grant_type"], "client_credentials")
                return {
                    "access_token": "app-token",
                    "expires_in": 3600,
                    "token_type": "bearer",
                }
            self.assertEqual(route.path, "oauth2/validate")
            if route.headers["Authorization"] == "Bearer app-token":
                return {"client_id": "app", "expires_in": 3600, "scopes": []}
            self.assertEqual(route.headers["Authorization"], "OAuth token")
            return {
                "client_id": "app",
                "expires_in": 14400,
                "login": "mybot",
                "user_id": "99",
                "scopes": ["chat:read", "chat:edit"],
            }

        errors = io.StringIO()
        with (
            patch.object(HTTPClient, "request", request),
            redirect_stderr(errors),
            self.assertRaises(SystemExit) as exit,
        ):
            main()
        self.assertEqual(exit.exception.code, 1)
        self.assertIn("--authorize", errors.getvalue())
        self.assertIn("user:read:chat", errors.getvalue())
        self.assertNotIn("private", errors.getvalue())
        self.assertFalse(Path(".tio.tokens.json").exists())

    def test_missing_backend_reports_install_command_before_contacting_twitch(self):
        errors = io.StringIO()
        with (
            patch("importlib.util.find_spec", return_value=None),
            patch.object(
                HTTPClient,
                "request",
                side_effect=AssertionError("unexpected Twitch request"),
            ),
            redirect_stderr(errors),
            self.assertRaises(SystemExit),
        ):
            main()
        self.assertIn("uv sync --locked --extra", errors.getvalue())
