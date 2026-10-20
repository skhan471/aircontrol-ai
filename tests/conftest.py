"""Pytest configuration and custom marker filtering."""

import pytest


def pytest_addoption(parser):
    parser.addoption(
        "--run-windows-live",
        action="store_true",
        default=False,
        help="Run Windows live input integration tests injecting real OS mouse events.",
    )
    parser.addoption(
        "--run-hardware",
        action="store_true",
        default=False,
        help="Run tests requiring physical webcam hardware attached.",
    )


def pytest_collection_modifyitems(config, items):
    if not config.getoption("--run-windows-live"):
        skip_windows_live = pytest.mark.skip(
            reason="Requires --run-windows-live flag to inject real OS inputs."
        )
        for item in items:
            if "windows_live" in item.keywords:
                item.add_marker(skip_windows_live)

    if not config.getoption("--run-hardware"):
        skip_hardware = pytest.mark.skip(
            reason="Requires --run-hardware flag to run tests requiring physical webcam."
        )
        for item in items:
            if "hardware" in item.keywords:
                item.add_marker(skip_hardware)
