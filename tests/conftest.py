import pytest

from config import settings


@pytest.fixture
def mode_pose(monkeypatch):
    """Séquences et scènes historiques calibrées pour le point piloté MoveIt."""
    monkeypatch.setattr(settings, "GRASP_MODE", "pose")
