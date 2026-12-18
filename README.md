# Domovoy Automations

A home for my home automations that use [Domovoy](https://github.com/carlos-sarmiento/domovoy), a Python framework for writing Home Assistant apps.

## Current automations

- **Heating** switches the boiler on when a thermostat calls for heat, sends room sensor readings to the radiator valves, and applies named TRV schedules. It also creates a Home Assistant dashboard with a weekly runtime report. [Heating app](upstream_apps/heating_upstream.py) · [Controller](apps/heating_control.py)
- **Shuf camera alerts** forwards camera events from Home Assistant MQTT to Telegram when a chat is configured. [Alert app](upstream_apps/shuf_alerts_upstream.py)

The earlier bundled runtime also includes door-open alerts and snapshots, doorbell announcements, motion lights, and daily energy exports. Those apps are in [`apps/`](apps/) and are outside the upstream Compose service.

## Development setup

I use Docker and Docker Compose to run the same pinned Domovoy revision in development and on my server. Python 3.14 and the framework dependencies are installed in the image. [Dockerfile](Dockerfile.upstream)

```sh
git clone https://github.com/romaad/domovoy-automations.git
cd domovoy-automations
mkdir -p config/local
cp config/runtime.example.yml config/local/runtime.yml
cp heating.example.yml heating.yml
chmod 600 config/local/runtime.yml heating.yml
```

Set `HA_URL` and `HA_TOKEN` in `config/local/runtime.yml`. The token is a Home Assistant long-lived access token. Use an admin account for the calls that create helpers and dashboards. Set `DOMOVOY_DASHBOARD_TOKEN` to a separate password for the Domovoy web UI. The private files are Git-ignored and mounted read-only. [Runtime example](config/runtime.example.yml)

In `heating.yml`, map the boiler relay, thermostats and room sensors to your Home Assistant entities. Fill in `demand_thermostats` with the thermostats that can turn on the boiler. For camera alerts, set `SHUF_ALERTS_TELEGRAM_CHAT_ID` in `runtime.yml` after configuring the Home Assistant Telegram Bot integration. Set `SHUF_ALERTS_MQTT_TOPIC` for a custom topic. [Heating example](heating.example.yml)

Set `DOMOVOY_LOCAL_CONFIG_DIR` and `HEATING_CONFIG_FILE` in the Compose environment to mount private YAML from another directory or checkout. Values in `runtime.yml` override the matching environment settings. Existing upstream deployments can keep their `.env` while moving settings to YAML. [Compose configuration](compose.upstream.yml)

```sh
docker compose -f compose.upstream.yml up -d --build
docker compose -f compose.upstream.yml logs -f domovoy-upstream
```

Open [the local dashboard](http://127.0.0.1:8765/dashboard/) and sign in as `domovoy` with your dashboard password. Compose binds the dashboard to loopback by default. Settings saved in the dashboard survive a container replacement in the `domovoy-upstream-data` volume. The separate GraphQL listener stays inside the container.

The dashboard lists the heating toggle and demand sensor as read-only artifacts. Configure notification recipients in one list. Room sensors can refresh on a timer or when the reading changes. The weekly report gets its start day from the Home Assistant profile used by Domovoy.

Run one controller per Home Assistant instance. When moving from Home Assistant YAML or the bundled runtime, stop the old heating rules before starting this service. For an existing upstream installation, keep the Compose project and settings volume so the mixin can load previously saved schedules.

## Changes

- I put the old Home Assistant heating rules into a shared controller. It checks demand at startup and on state changes, looks up each TRV's supported inputs, falls back to the onboard sensor during an outage, and can publish flow temperature updates to ebusd over MQTT. [Heating controller](apps/heating_control.py)
- I added app-declared Lovelace dashboard support to Domovoy. The heating app creates an initial dashboard and updates its report card as the week progresses. [Domovoy PR #142](https://github.com/carlos-sarmiento/domovoy/pull/142)
- I moved the web dashboard to `DashboardMixin`. The heating app describes its settings, and the mixin renders the entity pickers and named, pausable schedules. The app shows heating history and sends a summary each time a schedule applies its TRV targets. [Domovoy PR #143](https://github.com/carlos-sarmiento/domovoy/pull/143)

## Testing

Build the upstream image and run the test suite in it. The tests use simulated Home Assistant state and cover schedule matching, overlaps, disabled schedules, notifications, and loading saved schedules in the dashboard.

```sh
docker build -f Dockerfile.upstream -t domovoy-automations:test .
docker run --rm --network none \
  -v "$PWD/tests:/app/tests:ro" \
  -v "$PWD/heating.example.yml:/app/heating.example.yml:ro" \
  domovoy-automations:test python -m unittest discover -s tests -v
```

### Updating my deployment

Run `~/code/domovoy-automations/deploy-haserver.sh up -d --build` from
any directory on haserver. The wrapper uses the main checkout, the existing
domovoy-upstream Compose project and its persistent settings volume.
Use `deploy-haserver.sh ps` or `deploy-haserver.sh logs --tail 50` to check it.

## TRV schedules

In Home heating, open TRV schedule and add one row per local time and
recurrence. Give each row an optional name such as “Weekday mornings”.
Choose every day, selected weekdays or a day of the month.
Use the switch beside a schedule name and select **Save settings** to pause
or resume that row. Disabled schedules keep their targets and timing. Rows
without an explicit `enabled` flag are active by default.
Pick the TRVs and their target temperatures, then save. For a morning and
evening routine, add two rows. A date missing from a month is skipped.
If rows match at the same minute, later rows override earlier ones only
for the TRVs they specify. Combine identical rules in a single row.

The picker generates five-field cron expressions with a fixed minute and
hour, any month, and either a day of the month or comma-separated weekdays
(Sunday 0 through Saturday 6). Other cron syntax is unsupported. Legacy
weekday/time rows still work with their original Monday-zero numbering.

Each run sends one summary to the configured notification recipients per
schedule with effective targets. The message lists the thermostat names
and setpoints, including targets already reached. Skipped and failed
updates are marked. The app removes the word “schedule” from the name
and uses the row number if no name remains. Delivery errors are logged
without retrying the temperature changes.

## Earlier deployment

The bundled Docker service reads Home Assistant connection settings from
`config/local/runtime.yml` and app mappings from `config/local/apps.yml`. Copy
`config/apps.example.yml` to `config/local/apps.yml` and fill in your entity
IDs and notification targets before starting the bundled service. The service
loads `heating_apps` by default. To load additional modules, set `DOMOVOY_APPS`
to a comma-separated list of module names without the `.py` extension.

For a cutover, disable the native Home Assistant automations **Turn boiler on
when heating is required**, **Switch boiler off when no heating is required**,
**Set boiler temp**, **Update TRV Living room**, and **Set office TRV external
temp**, then rebuild and start the service with `docker compose up -d --build`.
Check `docker compose logs domovoy` for the connection and app initialization.
The boiler reconciles against Home Assistant's current demand at startup.
Domovoy creates and reuses two app-owned Home Assistant helpers,
for the heating toggle and demand sensor. They appear as read-only app
artifacts in the dashboard. Use the app-owned input boolean in Home Assistant
to enable or disable heating. Set `legacy_heating_enabled_entity` in the
heating configuration to copy an existing toggle's state when the app first
creates its helper. The demand sensor uses the configured thermostat IDs.
Helper creation and configuration require a Home Assistant admin token.
TRV inputs receive the current sensor readings at startup, then refresh at
their configured intervals. Hive valves that use Auto Offset Mode take
integer hundredths of a degree. To roll back, stop Domovoy before re-enabling
the native automations.

In Domovoy, choose the TRV's climate entity and its room temperature
sensor. Domovoy discovers the external input, onboard temperature, and
source selector from the TRV's Home Assistant device. When supported,
it selects the onboard thermometer during a room sensor outage and
switches back to the room sensor when it returns.

At startup the app creates a **Home Heating** dashboard at
`/domovoy-heating/heating` if missing. It contains a heating toggle,
demand status, thermostat controls, and room temperature history. Once
created, you can customize it in Home Assistant.

### Bundled dashboard

The base Compose file publishes port 8765 on loopback. The
`compose.network.yml` override publishes it on the configured LAN and
Tailscale IPv4 addresses as well. Set `DOMOVOY_DASHBOARD_LAN_IP` and
`DOMOVOY_DASHBOARD_TAILSCALE_IP` to the server's addresses, then start Compose
with both files.

```sh
docker compose -f docker-compose.yml -f compose.network.yml up -d --build
```

Open port 8765 on either address in your browser.

The dashboard lists loaded apps. Configurable entity fields from an app's
Pydantic configuration get Home Assistant pickers limited to the field's
entity domain. Apps with entity IDs hard-coded in Python have no pickers for
those IDs. Entity updates show the selected app's assigned entities, current
states, and last-updated times. Runtime logs show the latest 120 lines and
include successful climate input writes.

Saving entity choices stores overrides in the `domovoy-data` Docker volume
and briefly restarts the automation process to apply them. The volume
also contains the rotating activity log. The dashboard has no separate login. Devices that can reach the published
port can make configuration changes.
