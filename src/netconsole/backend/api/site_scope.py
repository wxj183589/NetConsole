from __future__ import annotations

from netconsole.core.paths import PathResolver
from netconsole.services.site_storage import SiteRegistryRepository, SiteStorageError


def same_site_reference(paths: PathResolver, left: str | None, right: str | None) -> bool:
    """Compare a stable site ID and/or physical directory without guessing."""

    left_value = str(left or "").strip()
    right_value = str(right or "").strip()
    if not left_value or not right_value:
        return left_value == right_value
    if left_value.casefold() == right_value.casefold():
        return True
    registry = SiteRegistryRepository(paths)
    try:
        left_record = registry.get(left_value)
    except SiteStorageError:
        try:
            left_record = registry.get_by_directory_name(left_value)
        except SiteStorageError:
            left_record = None
    try:
        right_record = registry.get(right_value)
    except SiteStorageError:
        try:
            right_record = registry.get_by_directory_name(right_value)
        except SiteStorageError:
            right_record = None
    if left_record is None or right_record is None:
        return False
    return left_record.root_path.resolve() == right_record.root_path.resolve()


__all__ = ["same_site_reference"]
