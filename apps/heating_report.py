"""Home Assistant's week-to-date heating report."""


from babel import Locale, UnknownLocaleError
from babel.core import get_global


WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


async def first_weekday(hass):
    profile = (await hass.command("frontend/get_user_data", key="language")).get("value") or {}
    preferred = profile.get("first_weekday", "language")
    days = tuple(day.lower() for day in WEEKDAYS)
    if preferred in days:
        return days.index(preferred)
    language = profile.get("language") or (await hass.command("get_config")).get("language", "en-GB")
    try:
        locale = Locale.parse(language, sep="-")
        if not locale.territory:
            likely = get_global("likely_subtags").get(str(locale))
            if likely:
                locale = Locale.parse(likely)
        return locale.first_week_day
    except (UnknownLocaleError, ValueError):
        return 0


async def weekly_report_card(hass, demand_entity, boiler_entity, weekday):
    registry = await hass.command("config/entity_registry/list")
    days_ago = "now().weekday()" if weekday == 0 else f"(now().weekday() - {weekday}) % 7"
    week_start = f"today_at() - timedelta(days={days_ago})"
    start = "{{ " + week_start + " }}"
    end = "{{ now() }}"

    async def hours_sensor(suffix, source):
        slug = f"domovoy_home_heating_control_weekly_{suffix}_hours"
        existing = next((item for item in registry
                         if item["platform"] == "history_stats" and
                         (item["entity_id"] == f"sensor.{slug}" or item.get("original_name") == slug)), None)
        if existing:
            await hass.ensure_history_stats_window(existing["config_entry_id"], start, end)
            return existing["entity_id"]
        entry_id = await hass.create_config_entry("history_stats", [
            {"name": slug, "entity_id": source, "type": "time"},
            {"state": ["on"]},
            {"start": start, "end": end},
        ])
        entities = await hass.command("config/entity_registry/list")
        return next(item["entity_id"] for item in entities if item["config_entry_id"] == entry_id)

    demand = await hass.command("config/entity_registry/get", entity_id=demand_entity)
    created_at = demand.get("created_at")
    coverage_note = []
    if created_at is not None:
        coverage_note = [
            "",
            "{% set week_start = " + week_start + " %}",
            f"{{% if {created_at} > as_timestamp(week_start) %}}",
            f"Request history begins {{{{ as_local(as_datetime({created_at})).strftime('%A %d %B at %H:%M') }}}}.",
            "{% endif %}",
        ]

    demand_hours = await hours_sensor("request", demand_entity)
    relay_hours = await hours_sensor("boiler_rt", boiler_entity)
    return {
        "type": "markdown",
        "title": "Weekly heating report",
        "content": "\n".join([
            f"Week to date · {WEEKDAYS[weekday]} 00:00 to now",
            "",
            "| Metric | Total |",
            "| :-- | --: |",
            f"| Heating request | {{{{ states('{demand_hours}', with_unit=true) if has_value('{demand_hours}') else 'Unavailable' }}}} |",
            f"| Boiler RT on | {{{{ states('{relay_hours}', with_unit=true) if has_value('{relay_hours}') else 'Unavailable' }}}} |",
            "| Boiler energy | Unavailable · no verified kWh meter |",
            *coverage_note,
        ]),
    }
