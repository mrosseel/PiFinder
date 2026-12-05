"""
The layout of the data packs (ADR 0040).

A pack is a folder tree. Its files fall into groups: a top-level folder is a
group, and the files at the top level form the group ``top``. Each group is
cut into a fixed number of shards. A file goes to a shard by the sha256 of
its path inside the group, so a new file always goes to the same shard. CI,
the adoption on a migrated card and the app must use the same rule, so each
pack has one PackSpec here. A pack overrides only what differs from the
defaults.
"""

import base64
import hashlib
import os
import stat
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import BinaryIO, Callable, Dict, List, Optional, Tuple

TOP_GROUP = "top"
SHARD_LIMIT = 256 * 1024 * 1024  # the patch window of the differ (ADR 0036)


def _all_files(rel_path: PurePosixPath) -> bool:
    return True


@dataclass(frozen=True)
class PackSpec:
    name: str
    format_version: int
    base_url: str
    # The groups to expect, in order. None: every top-level folder, and
    # ``top`` when files are at the top level.
    groups: Optional[Tuple[str, ...]] = None
    shards_per_group: int = 1
    # Which files of the source belong to the pack.
    include: Callable[[PurePosixPath], bool] = _all_files


def _poss_image(rel_path: PurePosixPath) -> bool:
    return len(rel_path.parts) == 2 and rel_path.name.endswith("_POSS.jpg")


# The POSS images in the layout of PiFinder_data/catalog_images, 4.0 GB. Each
# folder holds about 408 MiB, so 4 shards of about 102 MiB per folder. SDSS
# images and stray files (.DS_Store) are left out.
CATALOG_IMAGES = PackSpec(
    name="catalog-images",
    format_version=1,
    base_url="https://files.pifinder.eu/catalog-images",
    groups=tuple(str(i) for i in range(10)),
    shards_per_group=4,
    include=_poss_image,
)

PACKS: Dict[str, PackSpec] = {spec.name: spec for spec in [CATALOG_IMAGES]}


def group_of(rel_path: PurePosixPath) -> str:
    return rel_path.parts[0] if len(rel_path.parts) > 1 else TOP_GROUP


def shard_index(spec: PackSpec, rel_path: PurePosixPath) -> int:
    """The shard of a file within its group. sha256, not hash(): Python
    salts hash() per process."""
    in_group = (
        rel_path
        if group_of(rel_path) == TOP_GROUP
        else rel_path.relative_to(rel_path.parts[0])
    )
    digest = hashlib.sha256(str(in_group).encode("utf-8")).hexdigest()
    return int(digest[:8], 16) % spec.shards_per_group


def shard_name(spec: PackSpec, group: str, index: int) -> str:
    """The store path name of a shard. It stays the same from one pack
    version to the next, so the differ finds the old shard as a patch base."""
    return f"{spec.name}-{group}-{index}"


def shard_of(spec: PackSpec, rel_path: PurePosixPath) -> str:
    return shard_name(spec, group_of(rel_path), shard_index(spec, rel_path))


def source_files(spec: PackSpec, root: Path) -> List[PurePosixPath]:
    """The files of the pack under root, as sorted relative paths."""
    files = []
    for path in root.rglob("*"):
        if path.is_file() and not path.is_symlink():
            rel_path = PurePosixPath(path.relative_to(root).as_posix())
            if spec.include(rel_path):
                files.append(rel_path)
    return sorted(files)


def plan_shards(spec: PackSpec, root: Path) -> Dict[str, List[PurePosixPath]]:
    """Map each shard name to the sorted relative paths of its files. With
    fixed groups, every shard of every group is in the map, also when empty."""
    files = source_files(spec, root)
    groups = spec.groups
    if groups is None:
        groups = tuple(sorted({group_of(f) for f in files}))
    plan: Dict[str, List[PurePosixPath]] = {
        shard_name(spec, group, index): []
        for group in groups
        for index in range(spec.shards_per_group)
    }
    for rel_path in files:
        name = shard_of(spec, rel_path)
        if name not in plan:
            raise ValueError(f"{rel_path} is in no group of {spec.name}")
        plan[name].append(rel_path)
    return plan


# ---------------------------------------------------------------- NAR hash
# The NAR of a path is the serialisation that Nix hashes. The NAR hash of a
# shard is the hash of its fixed-output derivation, so CI and the adoption
# on a migrated card compute it here, without Nix.

_NAR_BLOCK = 1 << 20


class _NarWriter:
    def __init__(self, sink: Callable[[bytes], None]):
        self.sink = sink
        self.size = 0

    def _write(self, data: bytes) -> None:
        self.sink(data)
        self.size += len(data)

    def _pad(self, length: int) -> None:
        if length % 8:
            self._write(b"\0" * (8 - length % 8))

    def string(self, data: bytes) -> None:
        self._write(len(data).to_bytes(8, "little"))
        self._write(data)
        self._pad(len(data))

    def contents(self, handle: BinaryIO, length: int) -> None:
        self._write(length.to_bytes(8, "little"))
        left = length
        while left:
            block = handle.read(min(_NAR_BLOCK, left))
            if not block:
                raise OSError(f"file changed while it was read: {handle.name}")
            self._write(block)
            left -= len(block)
        self._pad(length)

    def node(self, path: Path) -> None:
        info = os.lstat(path)
        self.string(b"(")
        self.string(b"type")
        if stat.S_ISREG(info.st_mode):
            self.string(b"regular")
            if info.st_mode & stat.S_IXUSR:
                self.string(b"executable")
                self.string(b"")
            self.string(b"contents")
            with open(path, "rb") as handle:
                self.contents(handle, info.st_size)
        elif stat.S_ISLNK(info.st_mode):
            self.string(b"symlink")
            self.string(b"target")
            self.string(os.fsencode(os.readlink(path)))
        elif stat.S_ISDIR(info.st_mode):
            self.string(b"directory")
            for name in sorted(os.listdir(os.fsencode(path))):
                self.string(b"entry")
                self.string(b"(")
                self.string(b"name")
                self.string(name)
                self.string(b"node")
                self.node(path / os.fsdecode(name))
                self.string(b")")
        else:
            raise OSError(f"not a file, link or folder: {path}")
        self.string(b")")


def nar_hash(path: Path) -> Tuple[str, int]:
    """The NAR hash of `path` in SRI form ("sha256-..."), and the NAR size.
    Nix stores the same two values for a valid store path."""
    digest = hashlib.sha256()
    writer = _NarWriter(digest.update)
    writer.string(b"nix-archive-1")
    writer.node(path)
    return "sha256-" + base64.b64encode(digest.digest()).decode(), writer.size
