"""Publish dashboard declarations supplied by Domovoy apps."""
from dataclasses import dataclass
import logging

from .hass import CommandError

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class DashboardSpec:
    url_path: str
    title: str
    icon: str
    config: dict
    show_in_sidebar: bool = True
    require_admin: bool = False


@dataclass(frozen=True)
class ManagedCard:
    dashboard_paths: tuple[str, ...]
    card_type: str
    title: str
    properties: dict


class Lovelace:
    def __init__(self, command):
        self.command = command

    async def publish(self, dashboard: DashboardSpec, cards: tuple[ManagedCard, ...] = ()):
        dashboards = await self.command("lovelace/dashboards/list")
        paths = {entry["url_path"] for entry in dashboards if entry.get("url_path")}
        path = dashboard.url_path
        if path not in paths:
            await self.command(
                "lovelace/dashboards/create", url_path=path, title=dashboard.title,
                show_in_sidebar=dashboard.show_in_sidebar, require_admin=dashboard.require_admin,
                icon=dashboard.icon,
            )
            paths.add(path)

        for url in sorted({path, *(url for card in cards for url in card.dashboard_paths)} & paths):
            try:
                config = await self.command("lovelace/config", url_path=url)
            except CommandError as exc:
                if exc.code != "config_not_found":
                    raise
                if url == path:
                    await self.command("lovelace/config/save", url_path=url, config=dashboard.config)
                    log.info("Bootstrapped Home Assistant dashboard at /%s", url)
                continue

            changed = False
            for card in cards:
                if url not in card.dashboard_paths:
                    continue
                for existing in self.cards_in(config):
                    if (existing.get("type"), existing.get("title")) != (card.card_type, card.title):
                        continue
                    if any(existing.get(key) != value for key, value in card.properties.items()):
                        existing.update(card.properties)
                        changed = True
            if changed:
                await self.command("lovelace/config/save", url_path=url, config=config)

    @staticmethod
    def cards_in(config):
        for view in config.get("views", []):
            for group in (view, *view.get("sections", [])):
                yield from group.get("cards", [])
