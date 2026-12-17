from datetime import datetime
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock

from upstream_apps.trv_schedule import TRVSchedule


class ScheduleTests(IsolatedAsyncioTestCase):
    async def test_calendar_and_overlaps(self):
        hass = AsyncMock()
        hass.states.get.return_value = SimpleNamespace(state="heat", attributes={"temperature": 15})
        clock = Mock()
        schedule = TRVSchedule([
            {"cron": "30 7 * * *", "temperature": 17},
            {"cron": "30 7 * * 0,1", "targets": {"climate.a": 18}},
            {"cron": "30 7 31 * *", "targets": {"climate.b": 19}},
            {"weekday": 2, "time": "07:30", "targets": {"climate.a": 20}},
        ], ["climate.a", "climate.b"], hass, Mock(), clock)
        for date, expected in [
            ("2026-05-31", [18, 19]), ("2026-06-01", [18, 17]),
            ("2026-06-02", [17, 17]), ("2026-06-03", [20, 17]), ("2026-06-30", [17, 17]),
        ]:
            hass.services.call.reset_mock()
            for time in ("07:29", "07:30", "07:30", "07:31"):
                clock.return_value = datetime.fromisoformat(f"{date}T{time}")
                await schedule.tick()
            calls = hass.services.call.await_args_list
            self.assertEqual([call.args[2]["temperature"] for call in calls], expected)
            self.assertEqual([call.kwargs["target"]["entity_id"] for call in calls], ["climate.a", "climate.b"])

    async def test_disabled_rules_and_reactivation(self):
        hass = AsyncMock()
        hass.states.get.return_value = SimpleNamespace(state="heat", attributes={"temperature": 15})
        now = lambda: datetime(2026, 6, 1, 7, 30)
        rule = {"cron": "30 7 * * *", "temperature": 19, "enabled": False}
        weekly = {"weekday": 0, "time": "07:30", "targets": {"climate.a": 22}, "enabled": False}
        await TRVSchedule([rule, weekly], ["climate.a"], hass, Mock(), now).tick()
        hass.states.get.assert_not_awaited()
        hass.services.call.assert_not_awaited()
        await TRVSchedule([rule | {"enabled": True}, weekly], ["climate.a"], hass, Mock(), now).tick()
        hass.services.call.assert_awaited_once_with(
            "climate", "set_temperature", {"temperature": 19}, target={"entity_id": "climate.a"},
        )

    async def test_one_message_per_run_for_all_recipients(self):
        from apps.heating_control import HeatingController

        hass = AsyncMock()
        hass.states.get.side_effect = [
            SimpleNamespace(state="heat", attributes={"friendly_name": "TRV_dining_table"}),
            SimpleNamespace(state="heat", attributes={"friendly_name": "office_trv", "temperature": 18}),
        ]
        config = SimpleNamespace(notify_targets=["notify.first", "notify.second"])
        controller = HeatingController(config, hass, Mock(), Mock(), {})
        schedule = TRVSchedule([
            {"cron": "0 7 * * *", "name": "Morning SCHEDULE", "targets": {"climate.a": 19.5, "climate.b": 18.0}},
            {"cron": "0 7 * * 1", "name": "Paused", "temperature": 25, "enabled": False},
        ], ["climate.a", "climate.b"], hass, Mock(), lambda: datetime(2026, 6, 1, 7), notify=controller.notify)
        await schedule.tick()
        await schedule.tick()
        self.assertEqual(hass.services.call.await_count, 2)
        hass.services.call.assert_awaited_with(
            "notify", "send_message",
            {"message": "Schedule Morning is being executed to set TRV dining table to 19.5°C, Office TRV to 18°C."},
            target={"entity_id": config.notify_targets},
        )

    async def test_overlaps_keep_winning_targets_and_report_skips(self):
        hass, notify = AsyncMock(), AsyncMock()
        hass.states.get.side_effect = [
            SimpleNamespace(state="heat", attributes={"temperature": 20}),
            None,
            SimpleNamespace(state="heat", attributes={"max_temp": 21}),
        ]
        schedule = TRVSchedule([
            {"cron": "0 7 * * *", "name": "Schedule", "temperature": 17},
            {"cron": "0 7 * * 1", "name": "Schedule Monday", "targets": {"climate.b": 19, "climate.c": 23}},
        ], ["climate.a", "climate.b", "climate.c"], hass, Mock(), lambda: datetime(2026, 6, 1, 7), notify=notify)
        await schedule.tick()
        self.assertEqual([c.args[0] for c in notify.await_args_list], [
            "Schedule 1 is being executed to set A to 17°C.",
            "Schedule Monday is being executed to set B to 19°C (skipped, unavailable), C to 23°C (skipped, out of range).",
        ])
        hass.services.call.assert_awaited_once()

    async def test_failed_delivery_does_not_retry_or_interrupt_heating(self):
        from apps.heating_control import HeatingController

        hass, log = AsyncMock(), Mock()
        hass.states.get.return_value = SimpleNamespace(state="heat", attributes={})
        hass.services.call.side_effect = [None, RuntimeError("notification failed")]
        controller = HeatingController(SimpleNamespace(notify_targets=["notify.test"]), hass, Mock(), log, {})
        schedule = TRVSchedule(
            [{"cron": "0 7 * * *", "temperature": 18}], ["climate.room"], hass, log,
            lambda: datetime(2026, 6, 1, 7), notify=controller.notify,
        )
        await schedule.tick()
        await schedule.tick()
        self.assertEqual([c.args[0] for c in hass.services.call.await_args_list], ["climate", "notify"])
        log.exception.assert_called_once()
