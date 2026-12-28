from logging import Logger
from pathlib import Path

from torch import Tensor
from transformers import GPT2Tokenizer as BaseGPT2Tokenizer

from scripbozo.interfaces.Tokenizer import Tokenizer
from scripbozo.util.CustomLogger import CustomLogger

log: Logger = CustomLogger(__name__).get_logger()


class GPT2Tokenizer(Tokenizer):
    wrappedTokenizer: BaseGPT2Tokenizer

    def __init__(self, model_path: str = "model") -> None:
        path = Path(model_path)
        bundled = (path / "tokenizer.json").is_file() or (
            (path / "vocab.json").is_file() and (path / "merges.txt").is_file()
        )
        self.wrappedTokenizer = BaseGPT2Tokenizer.from_pretrained(
            model_path if bundled else "gpt2"
        )
        newline = self.wrappedTokenizer.encode("\n")
        if len(newline) != 1:
            raise ValueError(
                "Expected one GPT-2 newline token. Check the tokenizer files."
            )
        self.newline_token_id = newline[0]

    def encode(self, message: str) -> Tensor:
        log.debug(f"encode: {message}")
        return self.wrappedTokenizer.encode(
            message + "\n", return_tensors="pt", truncation=True
        )

    def decode(self, tokenized: Tensor) -> str:
        log.debug(f"decode: {tokenized}")
        decoded = self.wrappedTokenizer.decode(tokenized)
        if isinstance(decoded, list):
            # Transformers 5 returns a batch for the [1, length] shape from encode.
            (decoded,) = decoded
        log.debug(f"decoded: {decoded}")
        return decoded
