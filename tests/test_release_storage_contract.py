from __future__ import annotations

from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_packaging_uses_dist_only_for_regeneratable_outputs() -> None:
    package_script = (
        ROOT / "apps" / "desktop_electron" / "scripts" / "package.mjs"
    ).read_text(encoding="utf-8")

    assert "'dist', '_build', 'backend-release'" in package_script
    assert "'dist', `v${version}`" not in package_script


def test_release_metadata_keeps_package_and_server_status_separate() -> None:
    installer = (ROOT / "scripts" / "build" / "build_installer.py").read_text(
        encoding="utf-8"
    )

    assert '"server_installation_status": "PENDING"' in installer
    assert '"version": manifest["app_version"]' in installer
    assert '"build_commit": commit' in installer
    assert '"build_timestamp": manifest["installer_build_time_utc"]' in installer
