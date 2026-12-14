"""Every test starts in English (the language is process-wide state in `ultimate_overlay.i18n`)."""
import pytest

from ultimate_overlay import i18n


@pytest.fixture(autouse=True)
def _english():
    i18n.load("en")
    yield
    i18n.load("en")
