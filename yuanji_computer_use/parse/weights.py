"""The model files the desktop perception reads, pinned to a commit and checked on first use.

Every file comes from the Hugging Face hub at a fixed commit, into the hub's own cache, so a moved
branch or a closed pull request cannot change what jev loads. The two weight files are checked
against their SHA-256 once per process. `HF_HUB_OFFLINE=1` keeps every call off the network; a
file that is not in the cache then fails with the command that fetches it.

A frozen `clicker.exe` with a `models` folder beside it reads that folder offline (see
`packaging/windows/clicker_entry.py`, which sets the cache before this module is imported). A file
missing from that install says to run the installer again. A checkout still says to run
`clicker-models fetch`.

`icon_detect_v3` is OmniParser's YOLOv9-E detector, MIT licensed. The earlier `icon_detect` is
Ultralytics-based and AGPL, and jev never reads it. The captioner shipped in the installer is
OmniParser's fine-tune of Florence-2, MIT licensed. Its weights are laid out for Microsoft's
remote code, which current transformers cannot run; jev loads them into transformers' own
Florence-2 class instead, with the config and processor of `florence-community/Florence-2-base-ft`,
an MIT-licensed conversion of Florence-2-base-ft to the layout that class reads. `JOSLEY` is the
same layout with different weights, and `QWEN` is Qwen3-VL-2B. Neither is in `ALL`, so
`clicker-models fetch` and the installer do not include them. A checkout downloads one the first
time that captioner is selected.
"""

from __future__ import annotations

import argparse
import functools
import hashlib
import sys
from dataclasses import dataclass, field
from pathlib import Path

from huggingface_hub import hf_hub_download
from huggingface_hub.errors import LocalEntryNotFoundError

FETCH_COMMAND = "clicker-models fetch"
CHUNK = 1 << 20


class WeightsError(RuntimeError):
    """A model file that is missing or is not the file jev pinned."""


@dataclass(frozen=True)
class Weights:
    """Files of one hub repository at one commit, and the SHA-256 of those worth checking."""

    repo: str
    revision: str
    files: tuple[str, ...]
    sha256: dict[str, str] = field(default_factory=dict)


OMNIPARSER_REVISION = "f55d0750e5b94db2125ef0b45b0fa4a85ddc59b4"

DETECTOR = Weights(
    "microsoft/OmniParser-v2.0",
    OMNIPARSER_REVISION,
    ("icon_detect_v3/model.pt",),
    {"icon_detect_v3/model.pt": "11c6cbb77f22569fab22d86c76407a83ec81ab89dbfe28279854822d6e3fb00c"},
)
CAPTIONER = Weights(
    "microsoft/OmniParser-v2.0",
    OMNIPARSER_REVISION,
    ("icon_caption/model.safetensors",),
    {"icon_caption/model.safetensors": "01b934b0fe2d07b181e2d07752f16ae27c9d0ea88ddffe13a9a003aa9680f233"},
)
# josley/florence-2-icon-caption is OmniParser's captioner fine-tuned further, MIT licensed, including
# on Chinese app icons. Same remote-code tensor names, so it loads through caption.native_state.
# Not in ALL: the installer stays on OmniParser unless CLICKER_ICON_CAPTIONER asks for this one.
JOSLEY_REVISION = "b3b297971184fa8ea8fa112ce8c36c5ac6c316fc"
JOSLEY = Weights(
    "josley/florence-2-icon-caption",
    JOSLEY_REVISION,
    ("model.safetensors",),
    {"model.safetensors": "08dd0a5e8521edaff9ca3af1b91696ca4eccbc404aa7f0668a08249d9a858802"},
)
# Qwen3-VL-2B-Instruct, Apache-2.0. One safetensors file, stored as bf16. Not in ALL: about 4 GB,
# and only fetched when CLICKER_ICON_CAPTIONER=qwen.
QWEN_REVISION = "89644892e4d85e24eaac8bacfd4f463576704203"
QWEN = Weights(
    "Qwen/Qwen3-VL-2B-Instruct",
    QWEN_REVISION,
    (
        "config.json",
        "generation_config.json",
        "preprocessor_config.json",
        "video_preprocessor_config.json",
        "tokenizer_config.json",
        "tokenizer.json",
        "vocab.json",
        "merges.txt",
        "chat_template.json",
        "model.safetensors",
    ),
    {
        "config.json": "bec4b3d446efa05807365c9e1cec03ac590836879d02f3a6da879971154bdd3b",
        "generation_config.json": "1e241830b48b397cb0900101421df5450baddc7adf01e5fc86b5615865f3bae4",
        "preprocessor_config.json": "27225450ac9c6529872ee1924fcb0962ff5634834f817040f444118116f4e516",
        "video_preprocessor_config.json": "7768af27c1fafa9cc9011c1dc20067e03f8915e03b63504550e11d5066986d13",
        "tokenizer_config.json": "c2da771801886ad9ae98181793ffd3dfb7f1af30f6f7c6a4e15d7dbba52e2399",
        "tokenizer.json": "a5d85b6dcc535e6b93115a9ef287e6132fdbf30270da6218194ba742261173c7",
        "vocab.json": "ca10d7e9fb3ed18575dd1e277a2579c16d108e32f27439684afa0e10b1440910",
        "merges.txt": "599bab54075088774b1733fde865d5bd747cbcc7a547c5bc12610e874e26f5e3",
        "chat_template.json": "6f8a6a55027e3da5160105556cda5dd69f6423f1c32645f6730d32de7773d0c4",
        "model.safetensors": "7de1838c87a5349b016c26a1c3f7d2bc400a3d485f95ef39a7059ffd734977a0",
    },
)
FLORENCE = Weights(
    "florence-community/Florence-2-base-ft",
    "0b03b6f15a4a211370fb204aee4e7dd48887ea37",
    (
        "config.json",
        "preprocessor_config.json",
        "processor_config.json",
        "tokenizer.json",
        "tokenizer_config.json",
        "vocab.json",
        "merges.txt",
        "added_tokens.json",
        "special_tokens_map.json",
    ),
)

ALL = (DETECTOR, CAPTIONER, FLORENCE)


class WeightStore:
    """定位、校验并下载感知模型的权重。"""

    @staticmethod
    def _missing(repo: str, filename: str) -> str:
        """What to tell the user when a pinned file is not available."""
        name = f"{repo}/{filename}"
        if getattr(sys, "frozen", False):
            return f"{name} is not in this install; the install is incomplete, run the installer again"
        return f"{name} is not in the local cache and the hub cannot be reached; run `{FETCH_COMMAND}` once while online"

    @staticmethod
    def path(weights: Weights, filename: str) -> Path:
        """The local path of one pinned file, downloading it into the hub cache if it is not there yet."""
        try:
            local = Path(hf_hub_download(weights.repo, filename, revision=weights.revision))
        except LocalEntryNotFoundError as exc:
            raise WeightsError(WeightStore._missing(weights.repo, filename)) from exc
        expected = weights.sha256.get(filename)
        if expected is not None:
            WeightStore.verify(local, expected, f"{weights.repo}/{filename}")
        return local

    @staticmethod
    def folder(weights: Weights, subfolder: str = "") -> Path:
        """Every file of `weights`, fetched, and the local folder that holds them (or their `subfolder`)."""
        paths = [WeightStore.path(weights, f) for f in weights.files]
        root = paths[0].parents[len(Path(weights.files[0]).parts) - 1]
        return root / subfolder if subfolder else root

    @staticmethod
    @functools.cache
    def verify(local: Path, expected: str, name: str) -> None:
        """Raise unless the file's SHA-256 is `expected`. Checked once per process per file."""
        digest = hashlib.sha256()
        with local.open("rb") as f:
            while chunk := f.read(CHUNK):
                digest.update(chunk)
        if digest.hexdigest() != expected:
            raise WeightsError(
                f"{name} at {local} has SHA-256 {digest.hexdigest()}, expected {expected}; delete it and fetch again"
            )

    @staticmethod
    def fetch_all() -> list[Path]:
        """Every pinned file, downloaded and checked: what `clicker-models fetch` does."""
        return [WeightStore.path(weights, f) for weights in ALL for f in weights.files]

    @staticmethod
    def versions() -> dict[str, str]:
        """Each repository and the commit jev reads it at, for a run's record."""
        return {weights.repo: weights.revision for weights in ALL}

    @staticmethod
    def record() -> dict[str, dict]:
        """Each repository's commit and the SHA-256 of its checked files: what a run's record names."""
        out: dict[str, dict] = {}
        for weights in ALL:
            entry = out.setdefault(weights.repo, {"revision": weights.revision, "sha256": {}})
            entry["sha256"].update(weights.sha256)
        return out

    @staticmethod
    def main(argv: list[str] | None = None) -> int:
        """`clicker-models fetch`: download and check every model file, to run offline afterwards."""
        parser = argparse.ArgumentParser(prog="clicker-models", description="The desktop perception's model files.")
        sub = parser.add_subparsers(dest="command", required=True)
        sub.add_parser("fetch", help="download every pinned model file into the Hugging Face cache and check it")
        sub.add_parser("versions", help="print each model repository and the commit jev reads it at")
        args = parser.parse_args(argv)
        if args.command == "versions":
            for repo, revision in WeightStore.versions().items():
                print(f"{repo} {revision}")
            return 0
        try:
            for local in WeightStore.fetch_all():
                print(local)
        except WeightsError as exc:
            print(f"clicker-models: {exc}", file=sys.stderr)
            return 1
        return 0


def main(argv: list[str] | None = None) -> int:
    return WeightStore.main(argv)
