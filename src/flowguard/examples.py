"""Standalone ASGI entry points for inspecting the synthetic fixture APIs."""

import os

from .fixtures import make_fixture

fault = "all" if os.getenv("FLOWGUARD_FIXTURE_FAULTY") == "1" else None
ecommerce = make_fixture("ecommerce", fault)
banking = make_fixture("banking", fault)
tasks = make_fixture("tasks", fault)
