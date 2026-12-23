"""Publish one validated release, restoring prior outputs on replacement errors."""
from __future__ import annotations

import shutil
import stat
from pathlib import Path
from typing import NamedTuple, Optional


class _Output(NamedTuple):
    staged: Path
    target: Path
    previous: Optional[Path]


class _RecoveryRequired(OSError):
    """The previous release could not be fully restored. Keep the staging area."""


def _prepare(sources: list[Path], dest: Path, work: Path) -> list[_Output]:
    pending = work / "new"
    previous = work / "previous"
    pending.mkdir()
    previous.mkdir()
    outputs: list[_Output] = []
    for source in sources:
        target = dest / source.name
        try:
            mode = target.lstat().st_mode
        except FileNotFoundError:
            backup = None
        else:
            if not stat.S_ISREG(mode):
                raise ValueError(f"Expected a regular release file at {target}")
            backup = previous / source.name
        outputs.append(_Output(pending / source.name, target, backup))

    for source, output in zip(sources, outputs):
        shutil.copyfile(source, output.staged)
        if output.previous is not None:
            shutil.copy2(output.target, output.previous)
            output.staged.chmod(output.previous.stat().st_mode & 0o777)
    return outputs


def _replace_all(outputs: list[_Output]) -> None:
    replaced: list[_Output] = []
    try:
        for output in outputs:
            output.staged.replace(output.target)
            replaced.append(output)
    except BaseException as error:
        failures = []
        for output in reversed(replaced):
            try:
                if output.previous is None:
                    output.target.unlink(missing_ok=True)
                else:
                    output.previous.replace(output.target)
            except OSError as failure:
                failures.append(str(failure))
        if failures:
            work = outputs[0].staged.parent.parent
            raise _RecoveryRequired(
                f"Publication failed ({error}). Recovery incomplete. Check {work} before retrying. "
                + " | ".join(failures)
            ) from error
        raise


def publish_outputs(sources: list[Path], dest: Path) -> None:
    """Stage beside the destination files. Each rename is atomic, the set is not."""
    dest.mkdir(parents=True, exist_ok=True)
    work = dest / ".anvil-publish"
    try:
        work.mkdir(mode=0o700)
    except FileExistsError as error:
        raise ValueError(f"Release busy or interrupted. Inspect {work} before retrying.") from error
    try:
        _replace_all(_prepare(sources, dest, work))
    except _RecoveryRequired:
        raise
    except BaseException:
        shutil.rmtree(work)
        raise
    else:
        shutil.rmtree(work)
