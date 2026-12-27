"""Local writes confined to a validated target, outside the agent search path until commit."""

from __future__ import annotations

import json
import os
import shutil
from contextlib import contextmanager
from datetime import datetime, timezone
from uuid import uuid4

from .bundle import NAME, fingerprint
from .errors import SkillError
from .manifest import FORMAT, inventory, scan


def make_receipt(before, bundle, action):
    target = before.target
    now = datetime.now(timezone.utc).isoformat()
    adopting = action == "adopt"
    files = before.hashes if adopting else bundle.hashes
    return dict(
        schema_version=FORMAT,
        name=NAME,
        **target.identity,
        agents=target.aliases,
        version=before.known_version if adopting else bundle.version,
        drun_version=bundle.version,
        origin="manual" if adopting else bundle.origin,
        files=files,
        digest=fingerprint(files),
        last_action=action,
        result="success",
        installed_at=(before.record or {}).get("installed_at", now),
        updated_at=now,
    )


def write_json(path, data):
    tmp = path.with_name(uuid4().hex + ".tmp")
    with tmp.open("x", encoding="utf-8") as stream:
        json.dump(data, stream, sort_keys=True)
        stream.flush()
        os.fsync(stream.fileno())
    try:
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


@contextmanager
def locked(target):
    path = target.record("locks")
    target.check(path, "file")
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        with path.open("x") as stream:
            stream.write(str(os.getpid()))
    except FileExistsError:
        raise SkillError(9) from None
    try:
        yield
    finally:
        path.unlink(missing_ok=True)


def assert_same(before, bundle, *, verifying=False):
    if scan(before.target, bundle, verifying=verifying) != before:
        raise SkillError(9)


def apply(before, bundle, action, changes):
    target = before.target
    with locked(target):
        assert_same(before, bundle)
        target.record().parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        record = None if action == "uninstall" else make_receipt(before, bundle, action)
        if action == "adopt":
            write_json(target.record(), record)
            try:
                after = scan(target, bundle)
                if after.record != record or after.hashes != before.hashes or after.problem:
                    raise SkillError(8)
            except BaseException:
                target.record().unlink()
                raise
            return
        switch(before, bundle, record, changes)


def prepare(stage, before, bundle, changes):
    if before.exists:
        shutil.copytree(before.target.path, stage, dirs_exist_ok=True, symlinks=True)
        if inventory(stage) != (before.hashes, before.dirs):
            raise SkillError(9)
    expected = before.hashes.copy()
    for name in changes["removed"]:
        (stage / name).unlink(missing_ok=True)
        expected.pop(name, None)
    for name in changes["added"] + changes["updated"]:
        dest = stage / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        if name in changes["added"] and dest.exists():
            raise SkillError(5)
        dest.write_bytes(bundle.documents[name])
        expected[name] = bundle.hashes[name]
    if changes["removed"] and (stage / "references").is_dir() and not any((stage / "references").iterdir()):
        (stage / "references").rmdir()
    if inventory(stage)[0] != expected:
        raise SkillError(8)
    return expected


def switch(before, bundle, record, changes):
    target = before.target
    journal = target.record("transactions")
    journal.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    target.path.parent.mkdir(parents=True, exist_ok=True)
    key = target.key + "-" + uuid4().hex
    stage = journal.parent / (key + ".stage")
    backup = target.state / "backups" / key
    backup.mkdir(parents=True, mode=0o700)
    stage.mkdir(mode=0o700)
    try:
        if before.record:
            write_json(backup / "receipt.json", before.record)
        expected = prepare(stage, before, bundle, changes)
        assert_same(before, bundle)
        write_json(journal, dict(**target.identity, stage=stage.name, backup=key))
        moved = placed = saved = False
        try:
            assert_same(before, bundle, verifying=True)
            if before.exists:
                target.path.rename(backup / "original")
                moved = True
            if any(stage.iterdir()):
                stage.rename(target.path)
                placed = True
            if record is None:
                target.record().unlink()
            else:
                write_json(target.record(), record)
            saved = True
            result = scan(target, bundle, verifying=True)
            if (
                result.problem
                or (record and result.status != "installed")
                or result.exists != placed
                or result.hashes != expected
                or result.record != record
            ):
                raise SkillError(8)
            journal.unlink()
        except BaseException:
            try:
                if placed:
                    target.path.rename(stage)
                if moved:
                    (backup / "original").rename(target.path)
                if saved:
                    if before.record:
                        write_json(target.record(), before.record)
                    else:
                        target.record().unlink(missing_ok=True)
                assert_same(before, bundle, verifying=True)
                journal.unlink()
            except BaseException as exc:
                raise SkillError(10) from exc
            raise
    finally:
        if not journal.exists():
            if stage.exists():
                shutil.rmtree(stage)
            if not any(backup.iterdir()):
                backup.rmdir()
