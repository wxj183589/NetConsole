from pathlib import Path

import pytest

from netconsole.core.runtime_environment import validate_v2_persistent_root_path
from netconsole.core.runtime_mode import RuntimeMode


def test_admission_is_side_effect_free_and_accepts_a_formal_v2_path() -> None:
    root = Path("C:/__netconsole_v2_admission_fixture__/formal-v2-root")

    assert validate_v2_persistent_root_path(root, mode=RuntimeMode.SERVER) == root
    assert not root.exists()


@pytest.mark.parametrize("name", ["NetConsoleData-dev-v2", "formal-v2-root"])
def test_admission_never_reads_or_creates_the_candidate(name: str) -> None:
    root = Path("C:/__netconsole_v2_admission_fixture__") / name

    assert not root.exists()
    assert validate_v2_persistent_root_path(root, mode=RuntimeMode.SERVER) == root
    assert not root.exists()


@pytest.mark.parametrize(
    "name",
    [
        "test-data",
        "_runs",
        "NetConsoleData",
        "NetConsoleData-dev",
    ],
)
def test_admission_rejects_test_and_legacy_root_names(name: str) -> None:
    root = Path("C:/") / name / "formal-v2-root"

    with pytest.raises(ValueError, match="TEST or legacy"):
        validate_v2_persistent_root_path(root, mode=RuntimeMode.SERVER)


def test_admission_rejects_test_runtime_and_real_data_fixture_mode(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = Path("C:/__netconsole_v2_admission_fixture__/formal-v2-root")
    with pytest.raises(ValueError, match="TEST runtime"):
        validate_v2_persistent_root_path(root, mode=RuntimeMode.TEST)

    monkeypatch.setenv("NETCONSOLE_DEV_REAL_DATA", "1")
    with pytest.raises(ValueError, match="real-data fixture"):
        validate_v2_persistent_root_path(root, mode=RuntimeMode.SERVER)
