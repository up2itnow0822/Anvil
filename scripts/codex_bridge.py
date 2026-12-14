"""Manage installer-owned Codex skill links without overwriting local skills."""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path


def previous_install(data: Path, bundle: Path) -> bool:
    try:
        meta = json.loads((data / ".install-meta.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(meta, dict) and meta.get("target") == "codex" and meta.get("install_dir") == str(bundle)


def unchanged_copy(entry: Path, old: Path) -> bool:
    """v1.1 copied one SKILL.md per directory. Leave ambiguous ownership alone."""
    for folder in (entry, old):
        doc = folder / "SKILL.md"
        if folder.is_symlink() or doc.is_symlink() or not doc.is_file() or list(folder.iterdir()) != [doc]:
            return False
    return (entry / "SKILL.md").read_bytes() == (old / "SKILL.md").read_bytes()


def sync(bundle: Path, previous: Path, data: Path, removing: bool) -> None:
    source = bundle / "skills"
    target = Path.home() / ".agents" / "skills"
    managed = previous_install(data, bundle)
    archive = None
    for entry in target.glob("anvil-*"):
        expected = source / entry.name
        if entry.is_symlink() and entry.readlink() == expected:
            if removing or not (expected / "SKILL.md").is_file():
                entry.unlink()
        elif managed and unchanged_copy(entry, previous / "skills" / entry.name):
            if archive is None:
                archive = Path(tempfile.mkdtemp(prefix="anvil-previous-", dir=target.parent))
                print(f"anvil install: preserved original copies at {archive}", file=sys.stderr)
            entry.rename(archive / entry.name)
    if not removing:
        install_links(source, target)


def install_links(source: Path, target: Path) -> None:
    target.mkdir(parents=True, exist_ok=True)
    for skill in source.glob("anvil-*/SKILL.md"):
        link = target / skill.parent.name
        if link.is_symlink() and link.readlink() == skill.parent:
            continue
        try:
            link.symlink_to(skill.parent, target_is_directory=True)
        except FileExistsError:
            print(f"anvil install: kept {link} unchanged. Check for a previous skill copy.", file=sys.stderr)


if __name__ == "__main__":
    sync(Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]), sys.argv[4] == "uninstall")
