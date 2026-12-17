"""Forward Shuf Local alerts from Home Assistant MQTT to Telegram."""

import os
from dataclasses import dataclass

from domovoy.applications import AppBase, AppConfigBase
from domovoy.applications.registration import register_app


@dataclass(frozen=True, kw_only=True)
class ShufAlertsConfig(AppConfigBase):
    chat_id: int
    topic: str


class ShufAlertsApp(AppBase[ShufAlertsConfig]):
    async def initialize(self):
        await super().initialize()
        self.delivered: dict[tuple[int, str], None] = {}
        self.sending: set[tuple[int, str]] = set()
        await self.hass.listen_trigger(
            {"platform": "mqtt", "topic": self.config.topic, "qos": 1},
            self.on_alert,
        )
        self.log.info("Listening for Shuf alerts on {topic}", topic=self.config.topic)

    async def on_alert(self, trigger):
        alert = trigger.get("payload_json")
        if not isinstance(alert, dict) or type(alert.get("event_id")) is not int or alert["event_id"] < 1:
            self.log.info("Ignored MQTT payload without a Shuf alert ID")
            return
        timestamp = alert.get("timestamp")
        camera = alert.get("camera_name")
        rule = alert.get("rule_name")
        summary = alert.get("summary")
        if not all(isinstance(value, str) for value in (timestamp, camera, rule, summary)):
            return

        event_id = alert["event_id"]
        key = (event_id, timestamp)
        if key in self.delivered or key in self.sending:
            return
        self.sending.add(key)
        try:
            await self.hass.call_service(
                "telegram_bot.send_message",
                throw_on_error=True,
                chat_id=self.config.chat_id,
                parse_mode="plain_text",
                message=f"Shuf camera alert A{event_id}\n{camera[:200]} · {rule[:200]}\n{summary[:3200]}",
            )
            self.delivered[key] = None
            if len(self.delivered) > 256:
                del self.delivered[next(iter(self.delivered))]
        finally:
            self.sending.discard(key)


if chat_id := os.environ.get("SHUF_ALERTS_TELEGRAM_CHAT_ID"):
    register_app(
        app_class=ShufAlertsApp,
        app_name="shuf_camera_alerts",
        config=ShufAlertsConfig(chat_id=int(chat_id), topic=os.environ.get("SHUF_ALERTS_MQTT_TOPIC", "shuf/alerts")),
    )
