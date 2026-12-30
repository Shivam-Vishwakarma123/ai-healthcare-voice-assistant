"""Ensure isolated cache and rate-limit state across independent pytest tests."""

from __future__ import annotations

import pytest

from app.auth.rate_limit import reset_auth_rate_limits
from app.core.cache import cache_delete_prefix, reset_local_cache


@pytest.fixture(autouse=True)
def _isolate_test_cache_and_limits():
    reset_local_cache()
    cache_delete_prefix("cv:pub:")
    cache_delete_prefix("cv:ver:")
    reset_auth_rate_limits()
    yield
    reset_local_cache()
    cache_delete_prefix("cv:pub:")
    cache_delete_prefix("cv:ver:")
    reset_auth_rate_limits()
