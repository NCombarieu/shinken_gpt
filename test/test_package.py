"""Each module of the package can be imported: dead code does not stay unnoticed."""

import importlib
import pkgutil
import warnings

import pytest

import shinken

MODULES = sorted(module.name for module in pkgutil.walk_packages(shinken.__path__, "shinken."))


@pytest.mark.parametrize("name", MODULES)
def test_import(name):
    with warnings.catch_warnings():
        # The former paths of the satellite links (shinken.pollerlink...) say so
        warnings.simplefilter("ignore", DeprecationWarning)
        importlib.import_module(name)


def test_all_the_packages_are_found():
    assert {"shinken.daemon", "shinken.daemons.arbiterdaemon", "shinken.misc.common",
            "shinken.objects.config", "shinken.discovery.discoverymanager"} <= set(MODULES)
