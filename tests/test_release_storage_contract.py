from __future__ import annotations

from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_packaging_uses_dist_only_for_regeneratable_outputs() -> None:
    package_script = (
        ROOT / "apps" / "desktop_electron" / "scripts" / "package.mjs"
    ).read_text(encoding="utf-8")

    assert "'dist', '_build', 'backend-release'" in package_script
    assert "'dist', `v${version}`" not in package_script
