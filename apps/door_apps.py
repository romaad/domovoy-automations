from pydantic import BaseModel, Field

from apps.config import bundled_app_config
from domovoy.applications import AppBase
from domovoy.applications.registration import register_app


class DoorNotificationsConfig(BaseModel):
    doors: list[str]
    cameras: list[str] = Field(default_factory=list)
    telegram_targets: list[str] = Field(default_factory=list)
    long_open_notify_targets: list[str] = Field(default_factory=list)


class DoorNotificationsApp(AppBase[DoorNotificationsConfig]):

    async def initialize(self):
        self.log.info("Initializing Door Notifications App")
        for door in self.config.doors:
            self.callbacks.listen_state(
                entity_id=door,
                callback=self.on_door_state_change
            )
            # Listen for open for 20 minutes
            self.callbacks.listen_state(
                entity_id=door,
                new="on",
                duration=20 * 60,
                callback=self.on_door_open_too_long
            )

    async def on_door_state_change(self, entity, old, new):
        if old == new: return
        state_obj = await self.hass.states.get(entity)
        friendly_name = state_obj.attributes.get("friendly_name", entity)

        status = "opened" if new == "on" else "closed"
        emoji = "🚪"

        # Send text notification
        await self.hass.services.call("notify", "notify", {"message": f"{friendly_name} was {status}"})

        # Take snapshot
        snapshot_file = f"/media/{entity}/door_{status}_snapshot.jpg"
        if self.config.cameras:
            await self.hass.services.call("camera", "snapshot", {
                "entity_id": self.config.cameras,
                "filename": snapshot_file
            })

        # Send Telegram Photo
        if self.config.cameras and self.config.telegram_targets:
            await self.hass.services.call("telegram_bot", "send_photo", {
                "target": self.config.telegram_targets,
                "file": snapshot_file,
                "caption": f"{emoji} {friendly_name} was {status}",
                "verify_ssl": True
            })

    async def on_door_open_too_long(self, entity, old, new):
        state_obj = await self.hass.states.get(entity)
        friendly_name = state_obj.attributes.get("friendly_name", entity)

        msg = f"{friendly_name} is left open for 20 minutes"
        self.log.info(msg)

        await self.hass.services.call("notify", "notify", {"message": msg})
        if self.config.long_open_notify_targets:
            await self.hass.services.call("notify", "send_message", {
                "message": msg,
                "target": self.config.long_open_notify_targets
            })


register_app(
    app_class=DoorNotificationsApp,
    app_name="door_notifications",
    config=DoorNotificationsConfig(**bundled_app_config("door_notifications")),
)
