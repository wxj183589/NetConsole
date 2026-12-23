"""Formal product Catalog machine-transfer scope selection."""
from contextlib import contextmanager
from types import SimpleNamespace

from netconsole.backend import v2_persistent_catalog_child as child


def test_formal_machine_entry_uses_local_source_when_peer_sources_exist():
    site = object()

    class Runtime:
        @contextmanager
        def hold_site(self):
            yield site, object(), object()

        @contextmanager
        def hold_local_source(self, selected):
            assert selected is site
            yield SimpleNamespace(source_id=17, generation_id=23)

    scope = child._machine_transfer_scope(Runtime(), SimpleNamespace(root=object()), 503)

    assert scope == (site, 17, 23)
