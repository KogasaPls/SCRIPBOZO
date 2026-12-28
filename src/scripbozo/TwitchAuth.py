import errno
import getpass
import json
import os
import time
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import parse_qs, urlsplit

import twitchio
from twitchio.authentication import OAuth, ValidateTokenPayload

CHAT_SCOPES = {"user:read:chat", "user:write:chat"}
REDIRECT_URI = "http://localhost:4343/oauth/callback"


class AuthError(ValueError):
    """An authentication error safe to show to the operator."""


@dataclass
class TwitchAuth:
    """Keep SCRIPBOZO's token file while TwitchIO manages validation and refresh."""

    path: Path
    nick: str

    async def authorize(self, client_id: str, client_secret: str) -> None:
        """One-time authorization code flow without a public callback server."""
        oauth = OAuth(
            client_id=client_id, client_secret=client_secret, redirect_uri=REDIRECT_URI
        )
        try:
            request = oauth.get_authorization_url(
                scopes=twitchio.Scopes(sorted(CHAT_SCOPES)), force_verify=True
            )
            print(
                f"Open this URL as {self.nick} and approve chat access:\n{request.url}"
            )
            callback = urlsplit(
                getpass.getpass("Paste the full localhost redirect URL: ").strip()
            )
            params = parse_qs(callback.query)
            if callback._replace(query="").geturl() != REDIRECT_URI or params.get(
                "state"
            ) != [request.state]:
                raise AuthError(
                    "Unexpected Twitch redirect URL or state. Run --authorize again."
                )
            if not params.get("code"):
                raise AuthError("Twitch did not grant authorization.")
            pair = await oauth.user_access_token(params["code"][0])
            self.verify(await oauth.validate_token(pair.access_token), client_id)
            self.save(pair.access_token, pair.refresh_token, pair.expires_in)
            print(f"Saved credentials for {self.nick} to {self.path}.")
        finally:
            await oauth.close()

    def read(self) -> tuple[str, str]:
        try:
            data = json.loads(self.path.read_text())
        except FileNotFoundError:
            data = {
                "auth_token": os.getenv("TWITCH_AUTH_TOKEN"),
                "refresh_token": os.getenv("TWITCH_AUTH_REFRESH_TOKEN"),
            }
        except json.JSONDecodeError:
            raise AuthError(f"Invalid JSON in {self.path}.") from None

        if isinstance(data, dict):
            token, refresh = data.get("auth_token"), data.get("refresh_token")
            if isinstance(token, str) and isinstance(refresh, str):
                token = token.strip().removeprefix("oauth:").strip()
                if token and refresh.strip():
                    return token, refresh.strip()
        raise AuthError(
            f"Missing Twitch token pair for {self.path}. Run with --authorize."
        )

    def verify(self, identity: ValidateTokenPayload, client_id: str) -> str:
        if not identity.user_id or not identity.login:
            raise AuthError("Chat requires a Twitch user token. Run with --authorize.")
        if identity.client_id != client_id:
            raise AuthError(
                "Twitch token does not match CLIENT_ID. Run with --authorize."
            )
        if identity.login.lower() != self.nick.lower():
            raise AuthError(
                "Twitch token does not match NICK. Run with --authorize as the bot."
            )
        missing = CHAT_SCOPES.difference(identity.scopes or ())
        if missing:
            raise AuthError(
                f"Missing {', '.join(sorted(missing))}. Run with --authorize."
            )
        return identity.user_id

    async def load(self, client: twitchio.Client) -> str:
        token, refresh = self.read()
        try:
            identity = await client.add_token(token, refresh)
        except twitchio.InvalidTokenException as error:
            # TwitchIO can include the actual token in its exception message.
            raise AuthError(
                f"Twitch token validation or refresh failed (HTTP {error.status}). Run with --authorize."
            ) from None
        user_id = self.verify(identity, client.http.client_id)
        # add_token can refresh before the client's setup hook even runs.
        current = client.tokens[user_id]
        if (current["token"], current["refresh"]) != (token, refresh):
            self.save(current["token"], current["refresh"], identity.expires_in)
        return user_id

    def save(self, token: str, refresh: str, expires_in: int) -> None:
        data = {
            "auth_token": token,
            "refresh_token": refresh,
            "creation_time": int(time.time()),
            "expires_in": expires_in,
        }
        path = self.path.resolve()
        contents = json.dumps(data, indent=4) + "\n"
        with NamedTemporaryFile("w", dir=path.parent, delete_on_close=False) as f:
            f.write(contents)
            f.close()
            try:
                os.replace(f.name, path)
            except OSError as error:
                # A Docker bind mount of just the token file cannot be renamed.
                if error.errno != errno.EBUSY:
                    raise
                path.write_text(contents)
