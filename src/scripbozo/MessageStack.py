from collections import deque
from dataclasses import dataclass

import torch
from torch import Tensor

from scripbozo.interfaces.Tokenizer import Tokenizer


@dataclass
class TokenWrapper:
    text: str
    tokens: Tensor | None = None


class MessageStack:
    """Keep recent text, without retaining EventSub payloads or their HTTP client."""

    def __init__(self, max_tokens: int) -> None:
        # Every message encodes at least a newline, even a bare mention.
        self._messages: deque[TokenWrapper] = deque(maxlen=max_tokens)
        self._max_tokens = max_tokens

    def add_message(self, text: str) -> None:
        self._messages.append(TokenWrapper(text))

    def tokenize(self, tokenizer: Tokenizer) -> Tensor:
        """Encode only as much history as needed, then return it in chat order."""
        recent = []
        num_tokens = 0
        for message in reversed(self._messages):
            if message.tokens is None:
                message.tokens = tokenizer.encode(message.text)
            recent.append(message.tokens)
            num_tokens += message.tokens.shape[1]
            if num_tokens >= self._max_tokens:
                break

        return torch.cat(recent[::-1], dim=1)
