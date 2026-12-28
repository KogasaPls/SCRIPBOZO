import json
import tempfile
import unittest
from pathlib import Path

import torch
from transformers import GPT2Config, GPT2LMHeadModel

from scripbozo.GPT2Model import GPT2Model
from scripbozo.GPT2Tokenizer import GPT2Tokenizer
from scripbozo.ModelConfig import ModelConfig


class ModelTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name)
        (self.path / "vocab.json").write_text(
            json.dumps({"a": 0, "b": 1, "Ċ": 2, "<|endoftext|>": 3})
        )
        (self.path / "merges.txt").write_text("#version: 0.2\n")

    def test_use_bundled_tokenizer_for_prompts_and_stop_token(self):
        tokenizer = GPT2Tokenizer(str(self.path))
        tokens = tokenizer.encode("ab")
        self.assertEqual(tokens.tolist(), [[0, 1, 2]])
        self.assertEqual(tokens.dtype, torch.int64)
        self.assertEqual(tokenizer.newline_token_id, 2)
        self.assertEqual(tokenizer.decode(tokens[0]), "ab\n")
        self.assertEqual(tokenizer.decode(tokens), "ab\n")

    def test_missing_newline_is_reported_before_generation(self):
        (self.path / "vocab.json").write_text('{"a":0}')
        with self.assertRaisesRegex(ValueError, "newline"):
            GPT2Tokenizer(str(self.path))

    def test_legacy_padding_id_outside_vocabulary_does_not_reach_generation(self):
        config = GPT2Config(
            n_layer=1,
            n_head=1,
            n_embd=8,
            n_positions=16,
            vocab_size=4,
            bos_token_id=3,
            eos_token_id=3,
        )
        GPT2LMHeadModel(config).save_pretrained(self.path)
        # Older checkpoints kept generation parameters in the model config.
        (self.path / "generation_config.json").unlink(missing_ok=True)
        config_path = self.path / "config.json"
        data = json.loads(config_path.read_text())
        data.update(pad_token_id=4, max_length=512)
        config_path.write_text(json.dumps(data))
        model = GPT2Model(
            ModelConfig(
                {
                    "model_path": str(self.path),
                    "cuda_device": "cpu",
                    "output_max_tokens": 2,
                    "top_k": 2,
                }
            )
        )
        model.newline_token_id = 2
        self.assertEqual(model.wrappedModel.generation_config.pad_token_id, 3)
        out = model.generate(model_input=torch.tensor([[0, 1, 2]]))
        self.assertIn(len(out), (1, 2))
        self.assertEqual(json.loads(config_path.read_text())["pad_token_id"], 4)
