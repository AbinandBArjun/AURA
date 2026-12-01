"""Load the pinned cl100k_base vocabulary without tiktoken's download path."""

from base64 import b64decode
from pathlib import Path

from tiktoken import Encoding

from app.core.model_assets import TOKENIZER_FILENAME, TOKENIZER_FILES, bundle_path, verify_files


def load_local_tokenizer(root: Path, name: str) -> Encoding:
    if name != "cl100k_base":
        raise ValueError("Verified-local tokenizer requires cl100k_base")
    directory = bundle_path(root) / "tokenizer"
    verify_files(directory, TOKENIZER_FILES)
    ranks = {}
    for line in (directory / TOKENIZER_FILENAME).read_bytes().splitlines():
        if line:
            token, rank = line.split()
            ranks[b64decode(token)] = int(rank)

    # Same pattern and special tokens as tiktoken 0.14.0's cl100k_base.
    return Encoding(
        name=name,
        pat_str=r"'(?i:[sdmt]|ll|ve|re)|[^\r\n\p{L}\p{N}]?+\p{L}++|\p{N}{1,3}+| ?[^\s\p{L}\p{N}]++[\r\n]*+|\s++$|\s*[\r\n]|\s+(?!\S)|\s",
        mergeable_ranks=ranks,
        special_tokens={
            "<|endoftext|>": 100257,
            "<|fim_prefix|>": 100258,
            "<|fim_middle|>": 100259,
            "<|fim_suffix|>": 100260,
            "<|endofprompt|>": 100276,
        },
    )
