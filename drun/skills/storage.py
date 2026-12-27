"""Local writes confined to a validated target, outside the agent search path until commit."""
from __future__ import annotations

import json
import os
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
    return dict(schema_version=FORMAT, name=NAME, **target.identity, agents=target.aliases,
                version=before.known_version if adopting else bundle.version,
                drun_version=bundle.version, origin="manual" if adopting else bundle.origin,
                files=files, digest=fingerprint(files), last_action=action, result="success",
                installed_at=(before.record or {}).get("installed_at", now), updated_at=now)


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


def apply(before, bundle, action):
    target = before.target
    with locked(target):
        assert_same(before, bundle)
        target.record().parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        record = make_receipt(before, bundle, action)
        if action == "adopt":
            write_json(target.record(), record)
            if scan(target, bundle).record != record:
                target.record().unlink()
                raise SkillError(8)
            return
        switch(before, bundle, record)


def switch(before, bundle, record):
    target = before.target
    journal = target.record("transactions")
    journal.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    target.path.parent.mkdir(parents=True, exist_ok=True)
    stage = journal.parent / (target.key + "-" + uuid4().hex + ".stage")
    stage.mkdir(mode=0o700)
    import shutil
    try:
        for name, content in bundle.documents.items():
            dest = stage / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(content)
        if inventory(stage)[0] != bundle.hashes:
            raise SkillError(8)
        assert_same(before, bundle)
        write_json(journal, dict(**target.identity, stage=stage.name))
        installed = False
        try:
            stage.rename(target.path)
            installed = True
            write_json(target.record(), record)
            result = scan(target, bundle, verifying=True)
            if result.status != "installed" or result.record != record:
                raise SkillError(8)
        except BaseException:
            if installed:
                target.path.rename(stage)
                target.record().unlink(missing_ok=True)
            raise
        finally:
            if not installed or stage.exists() or target.record().exists():
                journal.unlink()
    finally:
        if stage.exists():
            shutil.rmtree(stage)
