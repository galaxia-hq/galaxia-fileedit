"""Filer (tests/filer/), the test app this library's own tests use: its folder, and its backend's setup (loaded from
its package's file, filer/backend.py, as its process runs it). Galaxia's own (and its galaxia_app) imported first, as
an app's repository's tests import it (Galaxia's application_layer/testing/README.md)."""
import importlib.util
import os

import application_layer.testing  # noqa: F401 - Galaxia's (and its galaxia_app) first

FILER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "filer")


def filer():
    """Filer's backend's setup(galaxia) (filer/backend.py's), for FakeGalaxia."""
    spec = importlib.util.spec_from_file_location("filer_backend", os.path.join(FILER, "filer", "backend.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.setup
