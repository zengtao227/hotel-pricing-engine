from __future__ import annotations

from app.auth import unauthenticated_access_allowed


def test_retired_local_flag_opens_nothing() -> None:
    assert not unauthenticated_access_allowed({"HOTEL_ALLOW_LOCAL_UNAUTHENTICATED": "1"})


def test_public_demo_access_requires_explicit_flag() -> None:
    assert not unauthenticated_access_allowed({})
    assert unauthenticated_access_allowed({"HOTEL_ALLOW_UNAUTHENTICATED": "1"})
