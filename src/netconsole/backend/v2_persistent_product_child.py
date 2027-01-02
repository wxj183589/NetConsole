"""Fixed first-party Windows product child; Catalog has no product grant reader."""

import os
from pathlib import Path
import re
import sys
from typing import TextIO

from netconsole.backend.v2_persistent_catalog_child import _event, serve_from_parent as serve_catalog_from_parent
from netconsole.backend.v2_product_host_approval import (
    ProductCollectorApprovalProvider, SyslogApprovalBuilder, _bind_product_catalog_write_owner,
)
from netconsole.backend.v2_product_quick_ping_prepare import _windows_operator_directory
from netconsole.core.build_metadata import BUILD_METADATA_FILE, read_embedded_build_metadata
from netconsole.core.test_storage import safe_path
from netconsole.core.version import V2_PRODUCT_VERSION
from netconsole.services.job_center.windows_process_tree import bind_windows_process_lifetime


def serve_from_parent(control: TextIO, output: TextIO, **options) -> int:
    try:
        bind_windows_process_lifetime()
    except OSError as exc:
        print(f"Product Backend process job setup failed ({exc.errno}): {exc.strerror}", file=sys.stderr)
        _event(output, "startup-blocked")
        return 1
    return serve_catalog_from_parent(control, output, **options)


def serve_product_from_parent(
    control: TextIO, output: TextIO, *, build_syslog_approval: SyslogApprovalBuilder | None = None,
    product_approval_provider: ProductCollectorApprovalProvider | None = None,
) -> int:
    # Quick Ping is available only when an independent grant names an
    # existing admission and all pre-provisioned native identities. Syslog
    # uses the default native grant consumer unless a trusted builder is injected.
    if product_approval_provider is not None and (
        type(product_approval_provider) is not ProductCollectorApprovalProvider or build_syslog_approval is not None
    ):
        raise TypeError("product collector provider requires one independent Host source")
    return serve_from_parent(
        control, output, product_approval_provider=(
            product_approval_provider if product_approval_provider is not None else ProductCollectorApprovalProvider(
                build_syslog_approval, catalog_write_owner_factory=_bind_product_catalog_write_owner,
            )
        ),
        allow_private_fit_ap_credential=(product_approval_provider is None and build_syslog_approval is None),
    )



def _packaged_renderer_root() -> Path:
    """Resolve only the approved frozen backend's installed renderer layout."""
    executable = Path(sys.executable)
    internal = executable.parent / "_internal"
    if (
        sys.platform != "win32" or getattr(sys, "frozen", False) is not True
        or not executable.is_absolute() or executable.name.casefold() != "netconsolebackend.exe"
        or Path(getattr(sys, "_MEIPASS", "")) != internal
        or safe_path(executable) != executable or not executable.is_file()
        or safe_path(internal) != internal or not internal.is_dir()
    ):
        raise ValueError("V2 frozen product backend layout is unavailable")
    renderer = internal / "netconsole" / "assets" / "desktop_renderer"
    for path in (renderer, renderer / "index.html", renderer / "assets"):
        if safe_path(path) != path:
            raise ValueError("V2 frozen product renderer is not canonical")
    if not (renderer / "index.html").is_file() or not (renderer / "assets").is_dir():
        raise ValueError("V2 frozen product renderer is unavailable")
    return renderer


def _embedded_backend_build(executable_root: Path) -> dict[str, str | bool] | None:
    path = executable_root / "_internal" / "netconsole" / "assets" / "runtime" / BUILD_METADATA_FILE
    try:
        if safe_path(path) != path or not path.is_file():
            return None
        metadata = read_embedded_build_metadata(executable_root, internal_only=True)
    except (OSError, ValueError, RecursionError):
        return None
    version, commit, dirty = (metadata.get(key) for key in ("product_version", "backend_commit", "build_dirty"))
    if (
        version != V2_PRODUCT_VERSION
        or not isinstance(commit, str) or re.fullmatch(r"[0-9a-f]{40}", commit) is None or commit == "0" * 40
        or metadata.get("git_commit_full") != commit or metadata.get("git_commit_short") != commit[:8]
        or metadata.get("app_version") not in (version, f"v{version}")
        or metadata.get("build_source") not in ("git-release", "git-development") or type(dirty) is not bool
    ):
        return None
    return {"version": version, "commit": commit, "dirty": dirty}


def packaged_main() -> int:
    """Only the installed, fixed Windows command can consume packaged authority."""
    if sys.stdout is None:
        return 1
    try:
        if (
            sys.argv[1:] != ["--v2-product-child"] or sys.stdin is None
            or os.environ.get("NETCONSOLE_RUNTIME_MODE") not in (None, "", "desktop-packaged")
            or os.environ.get("NETCONSOLE_STORAGE_MODE") == "isolated_test"
            or os.environ.get("NETCONSOLE_DEV_REAL_DATA") == "1"
        ):
            raise ValueError("V2 frozen product requires its fixed managed invocation")
        renderer = _packaged_renderer_root()
        operator = _windows_operator_directory()
    except (OSError, RuntimeError, ValueError):
        _event(sys.stdout, "startup-blocked")
        return 1
    os.environ["NETCONSOLE_RUNTIME_MODE"] = "desktop-packaged"
    return serve_from_parent(
        sys.stdin, sys.stdout, product_approval_provider=ProductCollectorApprovalProvider(
            catalog_write_owner_factory=_bind_product_catalog_write_owner,
        ),
        fixed_operator_directory=operator, bundled_renderer_root=renderer, allow_private_fit_ap_credential=True,
        backend_build=_embedded_backend_build(Path(sys.executable).parent),
    )

def main() -> int:
    if sys.platform != "win32" or len(sys.argv) != 1:
        _event(sys.stdout, "startup-blocked")
        return 1
    return serve_product_from_parent(sys.stdin, sys.stdout)


if __name__ == "__main__":
    raise SystemExit(main())
