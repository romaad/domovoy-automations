"""Provision persistent Home Assistant helpers owned by an app."""
from dataclasses import dataclass

import asyncio
import logging
import re

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Artifact:
    name: str
    domain: str
    label: str
    template: str | None = None
    seed_from: str | None = None

    async def ensure(self, client, app_name: str) -> str:
        slug = f"domovoy_{app_name}_{self.name}"
        entity_id = f"{self.domain}.{slug}"
        platform = "template" if self.domain == "binary_sensor" else self.domain
        registry = await client.command("config/entity_registry/list")
        existing = next((entry for entry in registry
                         if entry["platform"] == platform and (
                             entry["entity_id"] == entity_id or
                             (entry.get("original_name") == slug
                              and entry["entity_id"].startswith(self.domain + "."))
                         )), None)
        if existing:
            if self.template is not None:
                await client.ensure_options(existing["config_entry_id"], {"state": self.template})
            return existing["entity_id"]
        if await client.states.get(entity_id):
            raise RuntimeError(f"Cannot create artifact: {entity_id} is already in use")

        if self.domain == "input_boolean":
            seed = await client.states.get(self.seed_from) if self.seed_from else None
            result = await client.command("input_boolean/create", name=slug)
            entity_id = f"{self.domain}.{result['id']}"
            if seed and seed.state == "on":
                await client.services.call("input_boolean", "turn_on", target={"entity_id": entity_id})
        else:
            if self.template is None:
                raise ValueError("Configure thermostat demand sources before creating the demand helper")
            entry_id = await client.create_template_binary_sensor(slug, self.template)
            registry = await client.command("config/entity_registry/list")
            created = next((entry for entry in registry
                            if entry["config_entry_id"] == entry_id
                            and entry["entity_id"].startswith(self.domain + ".")), None)
            if created:
                entity_id = created["entity_id"]

        for _ in range(30):
            if await client.states.get(entity_id):
                log.info("Created Home Assistant artifact %s", entity_id)
                return entity_id
            await asyncio.sleep(0.2)
        raise RuntimeError(f"Home Assistant did not load artifact {entity_id}")

def heating_artifacts(sources: list[str] | None, legacy_toggle: str | None = None) -> tuple[Artifact, ...]:
    if sources is None:
        template = None
    else:
        if any(not re.fullmatch(r"climate\.[a-z0-9_]+", entity) for entity in sources):
            raise ValueError("Heating demand sources must be climate entity IDs")
        tests = [f"is_state_attr('{entity}', 'hvac_action', 'heating')" for entity in dict.fromkeys(sources)]
        template = "{{ " + (" or ".join(tests) or "false") + " }}"
    return (
        Artifact("heating_enabled", "input_boolean", "Heating enabled", seed_from=legacy_toggle),
        Artifact("heating_required", "binary_sensor", "Heating required", template=template),
    )
