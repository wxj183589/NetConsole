import os
import subprocess
import sys
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from shutil import copyfile
from uuid import UUID

import pytest

from netconsole.core.v2_identity_contract import DeviceKey, LocalDeviceBinding
from netconsole.repositories.v2_shadow import Shadow
from netconsole.storage.v2_shadow_switch import (
    GenerationPin,
    Pointer,
    ShadowSwitch,
    _encoded,
)

pytestmark = pytest.mark.skipif(
    os.name != "posix", reason="POSIX shadow switch protocol"
)


def uid(num):
    return str(UUID(int=num))


def dig(data):
    return sha256(data).hexdigest()


@pytest.fixture
def switch(tmp_path, monkeypatch):
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(tmp_path / "elsewhere"))
    root = tmp_path / "v2-b09-switch"
    root.mkdir(mode=0o700)
    fixture = Shadow(tmp_path / "v2-shadow", uid(1))
    fixture.create()
    copyfile(fixture.root / "v2-static.sqlite", root / "legacy.sqlite")
    return ShadowSwitch(root, uid(1), dig((root / "legacy.sqlite").read_bytes()))


def _candidate(switch, gen, fail=False):
    generation = uid(gen)
    directory = switch.root / generation
    directory.mkdir(mode=0o700)
    db = Shadow(directory / "v2-shadow", switch.site)
    db.create()
    db.register_binding(
        LocalDeviceBinding(
            uid(4), 1, DeviceKey(switch.site, uid(gen)), uid(8), "static"
        )
    )
    content = tuple(
        dig((db.root / f"v2-{name}.sqlite").read_bytes())
        for name in ("static", "dynamic", "tasks", "history")
    )
    for name in db.registered_files():
        (db.root / name).chmod(0o400)
    row_digest = dig(b"business row example")
    report = _encoded(
        {
            "version": 1,
            "site": switch.site,
            "generation": generation,
            "legacy_sha256": switch.legacy_sha256,
            "content_sha256": content,
            "comparisons": {
                "static.binding": [1, row_digest, "b" * 64 if fail else row_digest]
            },
        }
    )
    (directory / "parity.json").write_bytes(report)
    return GenerationPin(
        switch.site, generation, 1, switch.legacy_sha256, dig(report), content
    )


def test_failed_stage_never_publishes(switch):
    baseline = switch.select()
    assert baseline.path == switch.root / "legacy.sqlite"
    bad = _candidate(switch, 6, fail=True)
    with pytest.raises(ValueError, match="comparison"):
        switch.publish(Pointer(), bad)
    good = _candidate(switch, 7)
    with pytest.raises(ValueError, match="trusted site"):
        switch.publish(Pointer(), replace(good, site=uid(64)))
    with pytest.raises(ValueError, match="comparison"):
        switch.publish(Pointer(), replace(good, parity_sha256="c" * 64))
    with pytest.raises(ValueError, match="trusted site/source"):
        switch.publish(Pointer(), replace(good, legacy_sha256="c" * 64))
    unsealed = switch.root / good.generation / "v2-shadow" / "v2-tasks.sqlite"
    unsealed.chmod(0o600)
    with pytest.raises(ValueError, match="sealed"):
        switch.publish(Pointer(), good)
    assert switch.status() == Pointer()
    assert switch.select() == baseline
    assert not tuple(switch.root.glob("*.json"))


_HARD_EXIT_SCRIPT = """
import os,sys
from pathlib import Path
from netconsole.storage.v2_shadow_switch import GenerationPin, ShadowSwitch
switch=ShadowSwitch(Path(sys.argv[1]),sys.argv[2],sys.argv[3])
pin=GenerationPin(sys.argv[2],sys.argv[4],1,sys.argv[3],sys.argv[5],tuple(sys.argv[7:]))
replace=os.replace
def hard_exit(src,dst,*args,**kwargs):
    if dst=='reader.json' and sys.argv[6]=='before':
        os._exit(77)
    replace(src,dst,*args,**kwargs)
    if dst=='reader.json' and sys.argv[6]=='after':
        os._exit(77)
os.replace=hard_exit
switch.publish(switch.status(),pin)
"""


@pytest.mark.parametrize("phase", ["before", "after"])
def test_hard_exit_reader_still_selects_verified_old_or_new(switch, phase):
    old = _candidate(switch, 6)
    one = switch.publish(Pointer(), old)
    new = _candidate(switch, 7)
    env = {**os.environ, "PYTHONPATH": str(Path.cwd() / "src")}
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            _HARD_EXIT_SCRIPT,
            str(switch.root),
            switch.site,
            switch.legacy_sha256,
            new.generation,
            new.parity_sha256,
            phase,
            *new.content_sha256,
        ],
        env=env,
        timeout=20,
        check=False,
    )
    assert result.returncode == 77
    if phase == "before":
        assert switch.status() == one
        assert switch.select(old).generation == old.generation
        assert (
            switch.publish(one, new).revision == 2
        )  # reuse interrupted staged manifest
    assert switch.select(new, old).generation == new.generation


def test_previous_fallback_rollback_and_no_overwrite(switch):
    legacy = switch.root / "legacy.sqlite"
    pin = _candidate(switch, 6)
    one = switch.publish(Pointer(), pin)
    assert switch.publish(Pointer(), pin) == one  # identical immediate replay
    new = _candidate(switch, 7)
    with pytest.raises(ValueError, match="stale"):
        switch.publish(Pointer(), new)
    two = switch.publish(one, new)
    with pytest.raises(ValueError, match="active external pin"):
        switch.select(pin)
    with pytest.raises(ValueError, match="manifest conflict"):
        switch.publish(two, replace(new, parity_sha256="d" * 64))
    # Append bytes after publication simulates an unexpected candidate change.
    damaged = switch.root / new.generation / "v2-shadow" / "v2-static.sqlite"
    damaged.chmod(0o600)
    with damaged.open("ab") as handle:
        handle.write(b"x" * 4096)
    damaged.chmod(0o400)
    selection = switch.select(new, pin)
    assert selection.fallback and selection.generation == pin.generation
    with pytest.raises(ValueError, match="stale"):
        switch.rollback(one, pin)
    restored = switch.rollback(two, pin)
    assert restored.revision == 3 and switch.select(pin).generation == pin.generation
    assert dig(legacy.read_bytes()) == switch.legacy_sha256
    assert damaged.is_file()


def test_legacy_fallback_requires_original_closed_bytes(switch):
    new = _candidate(switch, 7)
    switch.publish(Pointer(), new)
    broken = switch.root / new.generation / "parity.json"
    broken.write_bytes(b"bad")
    selected = switch.select(new)
    assert selected.fallback and selected.generation is None
    Path(str(selected.path) + "-wal").touch()
    with pytest.raises(ValueError, match="without sidecars"):
        switch.select(new)


def test_rollback_to_legacy_preserves_cas_and_evidence(switch):
    pin = _candidate(switch, 6)
    one = switch.publish(Pointer(), pin)
    reverted = switch.rollback_legacy(one)
    assert reverted.revision == 2 and switch.status() == reverted
    assert switch.select().path == switch.root / "legacy.sqlite"
    assert (switch.root / f"{pin.generation}.json").is_file()
    with pytest.raises(ValueError, match="stale"):
        switch.publish(Pointer(), pin)
    assert switch.publish(reverted, pin).revision == 3
