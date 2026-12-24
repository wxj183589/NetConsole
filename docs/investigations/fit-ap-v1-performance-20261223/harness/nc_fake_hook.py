"""Import hook that swaps netmiko ConnectHandler for the fake transport when NC_FAKE_SITE is set."""

import importlib.abc
import importlib.machinery
import os
import sys

_TARGET = "netconsole.services.netmiko_connection"


class _Loader(importlib.abc.Loader):
    def __init__(self, inner):
        self.inner = inner

    def create_module(self, spec):
        return self.inner.create_module(spec)

    def exec_module(self, module):
        self.inner.exec_module(module)
        import fake_device

        module.ConnectHandler = fake_device.connect_handler


class _MeterLoader(importlib.abc.Loader):
    def __init__(self, inner):
        self.inner = inner

    def create_module(self, spec):
        return self.inner.create_module(spec)

    def exec_module(self, module):
        self.inner.exec_module(module)
        import sql_meter

        sql_meter.install(module)


class _Finder(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path, target=None):
        if fullname == "netconsole.core.performance_profiling" and os.environ.get("NC_SQLSTATS"):
            spec = importlib.machinery.PathFinder.find_spec(fullname, path)
            if spec is not None and spec.loader is not None:
                spec.loader = _MeterLoader(spec.loader)
            return spec
        if fullname != _TARGET or not os.environ.get("NC_FAKE_SITE"):
            return None
        spec = importlib.machinery.PathFinder.find_spec(fullname, path)
        if spec is not None and spec.loader is not None:
            spec.loader = _Loader(spec.loader)
        return spec


sys.meta_path.insert(0, _Finder())
