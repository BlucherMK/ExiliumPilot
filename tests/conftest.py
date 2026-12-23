"""Shared pytest fixtures for ExiliumPilot unit tests."""

import pytest

from exilium_pilot.core.events import EventBus


@pytest.fixture
def event_bus() -> EventBus:
    """Provide a fresh EventBus instance per test."""
    return EventBus()
