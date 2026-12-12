#!/usr/bin/env python3
"""Build and independently verify an exact, default-deny Pages archive."""

from __future__ import annotations

import argparse
import hashlib
import io
import json
from pathlib import Path, PurePosixPath
import tarfile

import privacy_gate as gate
from event_feed import validate_feed


# Deploy only browser resources. Operational files remain in the repository.
EXCLUDED = frozenset({
    ".github/workflows/privacy-gate.yml",
    "README.md",
    "release-allowlist.json",
    "release-manifest.json",
    "scripts/build_release_manifest.py",
    "scripts/collect_events.py",
    "scripts/ehime_schedule.py",
    "scripts/event_changes.py",
    "scripts/event_feed.py",
    "scripts/event_sources.py",
    "scripts/test_event_collection.py",
    "scripts/build_pages_artifact.py",
    "scripts/privacy_gate.py",
    "scripts/requirements-pdf.txt",
    "scripts/reviewed_event_changes.json",
    "scripts/reviewed_event_venues.json",
    "scripts/test_pages_release.py",
    "scripts/test_privacy_gate.py",
    "tests/event-model.test.mjs",
})


def release_files(root: Path, allowlist: dict) -> dict[str, bytes]:
    names = allowlist["allowed_files"]
    if len(names) != len(set(names)) or not EXCLUDED.issubset(names):
        raise ValueError("invalid release inventory")
    files = {}
    if any(name.startswith(("scripts/", "tests/", ".github/")) for name in set(names) - EXCLUDED):
        raise ValueError("operational files are not deployable")
    for name in sorted(set(names) - EXCLUDED):
        path = PurePosixPath(name)
        if path.is_absolute() or ".." in path.parts or str(path) != name:
            raise ValueError("unsafe release path")
        source = root / name
        if not source.is_file() or source.is_symlink() or not source.resolve().is_relative_to(root.resolve()):
            raise ValueError("unsafe release source")
        files[name] = source.read_bytes()
    return files


def verify_archive(archive: Path, expected: dict[str, bytes]) -> None:
    seen = set()
    directories = {"."} | {"./" + str(parent) for name in expected for parent in PurePosixPath(name).parents if str(parent) != "."}
    seen_directories = set()
    with tarfile.open(archive, "r:") as bundle:
        for member in bundle:
            if member.isdir():
                if member.name not in directories or member.name in seen_directories:
                    raise ValueError("unexpected or duplicate archive directory")
                if member.mode != 0o755 or member.uid or member.gid or member.uname or member.gname or member.pax_headers or member.mtime:
                    raise ValueError("unexpected directory metadata")
                seen_directories.add(member.name)
                continue
            name = member.name.removeprefix("./")
            if not member.name.startswith("./") or name in seen or name not in expected or not member.isfile():
                raise ValueError("unexpected, duplicate, or non-regular archive member")
            if member.uid or member.gid or member.uname or member.gname or member.pax_headers:
                raise ValueError("unexpected archive metadata")
            if member.mode != 0o644 or member.mtime != 0:
                raise ValueError("unexpected archive permissions or timestamp")
            payload = bundle.extractfile(member).read()
            if member.size != len(expected[name]) or payload != expected[name]:
                raise ValueError("archive bytes differ from the approved release")
            seen.add(name)
    if seen != set(expected) or seen_directories != directories:
        raise ValueError("archive inventory differs from the approved release")


def build_archive(destination: Path, expected: dict[str, bytes]) -> Path:
    destination.mkdir(parents=True, exist_ok=False)
    archive = destination / "artifact.tar"
    with tarfile.open(archive, "w", format=tarfile.USTAR_FORMAT) as bundle:
        # Match the directory-rooted layout used by GitHub's Pages uploader.
        directories = {"."} | {"./" + str(parent) for name in expected for parent in PurePosixPath(name).parents if str(parent) != "."}
        for name in sorted(directories):
            member = tarfile.TarInfo(name)
            member.type = tarfile.DIRTYPE
            member.mode = 0o755
            bundle.addfile(member)
        for name, data in sorted(expected.items()):
            member = tarfile.TarInfo("./" + name)
            member.size = len(data)
            member.mode = 0o644
            member.mtime = 0
            bundle.addfile(member, io.BytesIO(data))
    verify_archive(archive, expected)
    return archive


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--event-data", type=Path)
    args = parser.parse_args()
    destination = args.output_dir.resolve()
    if destination.is_relative_to(gate.ROOT.resolve()):
        raise SystemExit("artifact output must be outside the public repository")
    allowlist = json.loads(gate.ALLOWLIST_PATH.read_text(encoding="utf-8"))
    findings = gate.validate_worktree(allowlist) + gate.validate_manifest(allowlist)
    if findings:
        raise SystemExit("PAGES_ARTIFACT_REJECTED: release inventory or bytes failed validation")
    expected = release_files(gate.ROOT, allowlist)
    if args.event_data:
        try:
            incoming = args.event_data.resolve()
            if args.event_data.is_symlink() or incoming.is_relative_to(gate.ROOT.resolve()):
                raise ValueError("event feed must be a separate output")
            payload = incoming.read_bytes()
            validate_feed(payload)
            expected["data/events.json"] = payload
        except (OSError, ValueError, TypeError, KeyError):
            raise SystemExit("PAGES_ARTIFACT_REJECTED: collected event data failed validation") from None
    archive = build_archive(destination, expected)
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    print(f"PAGES_ARTIFACT_OK files={len(expected)} sha256={digest}")


if __name__ == "__main__":
    main()
