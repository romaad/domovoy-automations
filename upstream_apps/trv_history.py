"""Translate recorder states into a radiator thermostat chart."""

from collections.abc import Sequence
from math import isfinite

from domovoy.mixins.dashboard import (
    DashboardHistoryActivity,
    DashboardHistoryChart,
    DashboardHistorySample,
    DashboardHistorySeries,
)


def temperature(value: object) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool) and isfinite(value):
        return float(value)
    return None


def trv_history(samples: Sequence[DashboardHistorySample]) -> DashboardHistoryChart:
    target = []
    measured = []
    heating = []
    for sample in samples:
        attrs = sample.attributes if sample.state not in {"unknown", "unavailable"} else {}
        action = attrs.get("hvac_action")
        target.append((sample.timestamp, temperature(attrs.get("temperature"))))
        measured.append((sample.timestamp, temperature(attrs.get("current_temperature"))))
        heating.append((sample.timestamp, None if action in (None, "unknown", "unavailable") else action == "heating"))
    return DashboardHistoryChart(
        series=(
            DashboardHistorySeries(label="Target temperature", points=target),
            DashboardHistorySeries(label="Measured temperature", points=measured),
        ),
        activity=DashboardHistoryActivity(label="Heating", inactive_label="Idle", points=heating),
    )
