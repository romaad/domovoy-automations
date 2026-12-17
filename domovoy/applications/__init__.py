"""Domovoy application framework.

Provides AppBase and register_app so apps like heating_apps.py can be
written against a stable, minimal Home-Assistant automation runtime.
"""
from __future__ import annotations

import logging
from typing import Any, Generic, Optional, TypeVar

from ..artifacts import Artifact
from ..lovelace import Lovelace
from .registration import REGISTRY, register_app

__all__ = ["AppBase", "HassApi", "register_app", "REGISTRY"]

T = TypeVar("T")


class HassApi:
    """Thin facade handed to apps as `self.hass`."""

    def __init__(self, client):
        self._client = client
        self.states = client.states
        self.command = client.command
        self.create_config_entry = client.create_config_entry
        self.ensure_history_stats_window = client.ensure_history_stats_window
        self.ensure_options = client.ensure_options
        self.services = client.services
        self.dashboards = Lovelace(client.command)


class AppBase(Generic[T]):
    """Base class for domovoy apps.

    Subclasses declare a pydantic config model via `AppBase[MyConfig]` and
    implement `async def initialize(self)`.
    """

    artifacts: tuple[Artifact, ...] = ()

    def __init__(self, hass: Optional[HassApi] = None, log: Optional[logging.Logger] = None,
                 config: Any = None, **kwargs):
        self.hass = hass
        self.log = log if log is not None else logging.getLogger(self.__class__.__name__)
        self.config = config
        self.artifact_entities: dict[str, str] = {}
        self.callbacks = hass._client.callbacks if hass is not None else None

    async def initialize(self):
        raise NotImplementedError
