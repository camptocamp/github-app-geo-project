# Copyright (c) 2026, Camptocamp SA

"""Tests for the configuration module."""

import datetime as dt
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import redis.exceptions

from github_app_geo_project import configuration
from github_app_geo_project.settings import _AppConfig, _GitHubApp


def _app_config() -> dict[str, _AppConfig]:
    return {"test": _AppConfig(github_app=_GitHubApp(id=1, private_key="private-key"), modules=[])}


def _github_client(cache_strategy: Any, authenticated: AsyncMock) -> MagicMock:
    client = MagicMock()
    client.rest.apps.async_get_authenticated = authenticated
    return client


@pytest.mark.asyncio
async def test_get_github_application_falls_back_without_cache_on_redis_error() -> None:
    """A Redis failure must not prevent getting the application: retry with an un-cached client."""
    strategies: list[Any] = []

    def fake_github(auth: Any, cache_strategy: Any = None) -> MagicMock:
        strategies.append(cache_strategy)
        if cache_strategy is not None:
            authenticated: AsyncMock = AsyncMock(
                side_effect=redis.exceptions.TimeoutError("Timeout reading from redis:6380"),
            )
        else:
            authenticated = AsyncMock(return_value=MagicMock(parsed_data=MagicMock(slug="test-app")))
        return _github_client(cache_strategy, authenticated)

    with (
        patch.object(configuration.settings, "application_configs", _app_config()),
        patch.object(configuration.settings.redis, "host", "redis.example.com"),
        patch.object(configuration.githubkit, "GitHub", side_effect=fake_github),
        patch.object(configuration.githubkit, "AppAuthStrategy", MagicMock()),
    ):
        application = await configuration.get_github_application("test")

    assert application.slug == "test-app"
    assert application.aio_cache_strategy is None
    # The first client used the Redis cache strategy, the fallback one does not.
    assert len(strategies) == 2
    assert strategies[0] is not None
    assert strategies[1] is None


@pytest.mark.asyncio
async def test_get_github_application_reraises_the_redis_error_without_cache() -> None:
    """Without a cache strategy there is no fallback possible, the Redis error is re-raised."""

    def fake_github(auth: Any, cache_strategy: Any = None) -> MagicMock:
        authenticated = AsyncMock(
            side_effect=redis.exceptions.TimeoutError("Timeout reading from socket"),
        )
        return _github_client(cache_strategy, authenticated)

    with (
        patch.object(configuration.settings, "application_configs", _app_config()),
        patch.object(configuration.settings.redis, "host", None),
        patch.object(configuration.githubkit, "GitHub", side_effect=fake_github),
        patch.object(configuration.githubkit, "AppAuthStrategy", MagicMock()),
        pytest.raises(redis.exceptions.TimeoutError),
    ):
        await configuration.get_github_application("test")


@pytest.mark.asyncio
async def test_safe_async_redis_cache_degrades_to_no_cache() -> None:
    """Redis errors on the token cache degrade to a cache miss instead of failing the call."""
    client = MagicMock()
    client.get = AsyncMock(side_effect=redis.exceptions.TimeoutError("Timeout reading from socket"))
    client.set = AsyncMock(side_effect=redis.exceptions.ConnectionError("Connection closed"))
    cache = configuration._SafeAsyncRedisCache(client, "prefix")
    assert await cache.aget("key") is None
    await cache.aset("key", "value", dt.timedelta(seconds=10))


@pytest.mark.asyncio
async def test_safe_async_redis_cache_passes_through() -> None:
    """With a healthy Redis the safe cache behaves like the standard one."""
    client = MagicMock()
    client.get = AsyncMock(return_value=b"value")
    client.set = AsyncMock(return_value=True)
    cache = configuration._SafeAsyncRedisCache(client, "prefix")
    assert await cache.aget("key") == "value"
    await cache.aset("key", "value", dt.timedelta(seconds=10))
    client.set.assert_awaited_once()


@pytest.mark.asyncio
async def test_safe_redis_cache_strategy_uses_the_safe_cache() -> None:
    """The safe cache strategy returns the safe cache for the token storage."""
    strategy = configuration.SafeRedisCacheStrategy(MagicMock(), prefix="githubkit-")
    cache = await strategy.get_async_cache_storage()
    assert isinstance(cache, configuration._SafeAsyncRedisCache)
