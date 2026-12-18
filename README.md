# Ioniq 5 Monitor

Self-hosted dashboard for your Hyundai/Kia electric vehicle — state of charge, range, efficiency, daily energy breakdown, trip history, location, and more — running entirely on your own hardware with no cloud service or subscription involved.

It works by polling the same unofficial cloud API that the Bluelink / Kia Connect mobile apps use, storing the data in a local time-series database, and visualizing it with Grafana.

![stack](https://img.shields.io/badge/stack-Python%20%2B%20InfluxDB%20%2B%20Grafana-blue)

> **Disclaimer**: This project is not affiliated with, endorsed by, or supported by Hyundai, Kia, or Genesis. It uses an unofficial, reverse-engineered API via the [`hyundai_kia_connect_api`](https://github.com/Hyundai-Kia-Connect/hyundai_kia_connect_api) library (the same one behind the popular Home Assistant integration). That API can change or break at any time without notice, and using it is entirely at your own risk.

## What you get

A pre-built Grafana dashboard with:

- **State of charge & range** over time
- **Efficiency**: daily kWh/100km, plus a rolling 30-day trend gauge
- **Daily energy breakdown**: how much of your consumption was driving vs. climate vs. onboard electronics vs. battery conditioning — both in kWh and as a percentage
- **Trips**: distance, average/max speed, idle-time ratio per day
- **Charging**: charging power, time-to-full by method (AC / DC / mobile), your configured charge limits and the range they translate to
- **Schedule**: off-peak charging window and departure/preconditioning schedule, at a glance
- **Vehicle state**: doors/trunk/hood, lock state, ignition, climate control, tire pressure warnings, 12V battery health
- **Vehicle health**: per-tyre, washer fluid, brake fluid and smart-key battery warnings, the car's own 30-day consumption, target range at the charge limit, and an energy counter since your data starts
- **Monthly trips**: trip count, distance and drive time per month, plus a chart of trips by start hour
- **Battery health**: a rough usable-capacity trend estimated from your own data (set `BATTERY_CAPACITY_KWH` for a % of nominal)
- **Location**: last known position on a map
- **Weather**: daily temperature and precipitation from [Open-Meteo](https://open-meteo.com/) (free, no key), plotted against your efficiency and climate-control share, and recorded as the outside temperature at the start of each trip. The car's position, rounded to ~1 km, is sent to Open-Meteo to look up the weather; set `WEATHER_LATITUDE` / `WEATHER_LONGITUDE` to use a fixed location instead.
- **Charging forecast**: predicts the next days' energy use and the date the battery will drop below your charge threshold (`CHARGE_THRESHOLD_PCT`), from your usual weekday driving and the weather forecast. It is computed from data already stored (plus the Open-Meteo forecast), so it makes no extra Bluelink requests.

All of it lives in your own InfluxDB instance, so it's yours to keep, query, or export — the only thing that leaves your machine, besides the requests to Hyundai/Kia, is the approximate (about 1 km) location sent to Open-Meteo to look up the weather. Set `WEATHER_LATITUDE` / `WEATHER_LONGITUDE` to use a fixed location of your choice instead.

<img width="3024" height="5980" alt="image" src="https://github.com/user-attachments/assets/ee64b98b-f827-46b7-9da4-c6fe6a0b8170" />


## How it works

```
Bluelink / Kia Connect account
        │  (unofficial API, via hyundai_kia_connect_api)
        ▼
   poller (Python)  ──writes──▶  InfluxDB 2.x  ──queries──▶  Grafana dashboard
```

- **poller** — a small Python service that logs into your account and polls vehicle status, trip history, and daily energy stats on a schedule.
- **InfluxDB** — stores everything as time-series data.
- **Grafana** — a pre-provisioned dashboard, ready as soon as the stack starts.

Everything runs in Docker, on your own machine (a Raspberry Pi, a home server, a NAS, whatever you've got).

## Before you start: a note on API rate limits

Hyundai and Kia don't publish an official rate limit, but their backend **will** temporarily lock you out (usually with an error like *"maximum number of daily vehicle checks exceeded"*) if too many requests come from your account in a day — including from the official app itself. Community-sourced numbers ([bluelinky wiki](https://github.com/Hacksore/bluelinky/wiki/API-Rate-Limits)) suggest roughly:

| Region | Approx. daily limit |
|--------|---------------------|
| EU     | ~200 requests |
| USA    | ~30 requests (≈10 per action type) |
| CA     | not well documented; ~90s minimum between vehicle commands |

These aren't official, aren't guaranteed to stay accurate, and can vary by account. A few important, related facts:

- **Cached vs. forced requests are not equal.** A *cached* status check just reads the last data Hyundai/Kia's servers already have — cheap, and doesn't touch the car. A *forced refresh* wakes the car up over the mobile network to get fresh data — much more expensive, and the main known cause of unnecessary 12V battery drain on these cars.
- **This project defaults to being conservative** to stay well under any limit while running 24/7:
  - Status polling: every 60 minutes, **cached only**.
  - Trip polling: every 30 minutes, **cached only**.
  - Daily energy breakdown: every 4 hours, **cached only**.
  - Monthly trip summary: one extra request a day (two on the first run and when a new month starts), **cached only**.
  - The poller never forces a live refresh, so it never wakes the car.
- **Other apps count against the same limit.** If you also use the official Bluelink/Kia Connect app, a third-party integration (Home Assistant, Optiwatt, etc.), or run this monitor from more than one place at once, they all share the same per-account daily allowance.
- If you get locked out, it typically clears after 24 hours. If it keeps happening, increase `STATUS_POLL_MINUTES` / `TRIP_POLL_MINUTES` / `ENERGY_POLL_MINUTES` in your `.env` before doing anything else.

- **US accounts: the defaults are too frequent.** Trip polling alone makes 48+ requests a day, well over the ~30 US limit. Something like `STATUS_POLL_MINUTES=180`, `TRIP_POLL_MINUTES=240` and `ENERGY_POLL_MINUTES=720` keeps the total to roughly 20 a day.

**In short: the defaults are tuned for EU accounts running continuously (US accounts: see above). If you make polling more frequent, you're trading dashboard freshness for a real risk of getting rate-limited.**

## Requirements

- Docker + Docker Compose
- A Hyundai Bluelink, Kia Connect, or Genesis Connect account with a vehicle already registered
- ~2GB RAM free for the stack (see the Raspberry Pi notes below if you're tight on resources)

## Quick start

1. **Clone the repo and set up your credentials:**
   ```bash
   git clone https://github.com/YavorAtanasov/ioniq5-monitor.git
   cd ioniq5-monitor
   cp .env.example .env
   ```
   Edit `.env` with your Bluelink/Kia Connect username, password, PIN, region (`EU`/`US`/`CA`), and brand (`hyundai`/`kia`/`genesis`).

2. **(Recommended) Confirm your account's real field names first.** The underlying API varies subtly by brand, region, and car generation, so it's worth a one-time check before trusting any numbers:
   ```bash
   cd poller
   python3 -m venv venv
   source venv/bin/activate        # on Windows: venv\Scripts\activate
   pip install -r requirements.txt
   python dump_fields.py
   cd ..
   ```
   This writes everything your account actually returns to `poller/data/raw-*.json`, so you can sanity-check it if a panel ever looks wrong.

3. **Launch the stack:**
   ```bash
   docker compose up -d
   ```

4. **Open the dashboard:**
   - Grafana: [http://localhost:3000](http://localhost:3000) (login with `GRAFANA_ADMIN_USER` / `GRAFANA_ADMIN_PASSWORD` from your `.env`) — the "Ioniq 5 Monitor" dashboard is auto-provisioned and ready immediately.
   - InfluxDB UI: [http://localhost:8086](http://localhost:8086), if you want to query the raw data directly.

It can take a few polling cycles (up to an hour, by default) before the dashboard has enough data to look interesting — the first few charts will fill in as the poller runs.

## Configuration reference (`.env`)

| Variable | What it does |
|---|---|
| `BLUELINK_USERNAME` / `BLUELINK_PASSWORD` / `BLUELINK_PIN` | Your Bluelink/Kia Connect/Genesis Connect account credentials |
| `BLUELINK_BRAND` | `hyundai`, `kia`, or `genesis` |
| `BLUELINK_REGION` | `EU`, `US`, or `CA` |
| `BLUELINK_VIN` | (Optional) pick a specific vehicle if your account has more than one |
| `TZ` | The car's time zone, e.g. `Europe/Berlin` (default UTC). Trips are filed under the car's local date, so set this or late-evening trips can be missed. Daily stats are stamped at local midnight |
| `STATUS_POLL_MINUTES` | How often to check live status (cached, default 60) |
| `TRIP_POLL_MINUTES` | How often to check for new trips (cached, default 30) |
| `WEATHER_POLL_MINUTES` | How often to fetch weather from Open-Meteo (default 180) |
| `CHARGE_THRESHOLD_PCT` | State of charge (%) below which the forecast says to charge (default 20) |
| `FORECAST_DAYS` | Days of weather forecast to fetch, max 15 (default 7); also the charging forecast horizon |
| `WEATHER_LATITUDE` / `WEATHER_LONGITUDE` | Optional fixed location for the weather; empty uses the car's position, rounded to ~1 km |
| `ENERGY_POLL_MINUTES` | How often to pull the daily energy breakdown (cached, default 240 — see the rate-limit note above) |
| `BATTERY_CAPACITY_KWH` | Optional nominal battery size in kWh (e.g. `77.4` for IONIQ 5 Long Range 2022-24). Adds "% of nominal" to the battery-health panel |
| `INFLUX_*` / `GRAFANA_*` | Storage/dashboard credentials — the defaults in `.env.example` work out of the box for local/home use, but change the passwords if this will be reachable from outside your LAN |

> **`INFLUX_ORG`, `INFLUX_BUCKET`, `INFLUX_TOKEN` and the admin user/password only take effect the first time InfluxDB starts**, when it initializes its data volume. Changing them in `.env` afterwards doesn't change InfluxDB: the poller and Grafana then use values InfluxDB doesn't know, and writes/queries fail. Either change them in the InfluxDB UI as well, or start over with `docker compose down -v` (this **deletes all stored data**).

### Battery health (rough trend)

The poller estimates the battery's usable capacity from data it already stores: on days with no charging, the energy the car reports using (`consumed_kwh`) divided by the share of the battery lost that day (SoC drop). It is averaged over the last 30 days, written daily as `battery_health` and shown in the "Battery health (trend)" panel, together with the car's own range-at-100% estimate. It needs a few weeks of data, and nothing is written until at least 20 SoC points were lost on non-charging days.

Treat it as a trend, not a measurement: SoC lost while parked is not part of the consumed energy, which biases the estimate low; temperature changes it (cold winter days read lower); and SoC is a whole number, which limits the precision. A young battery is expected to look flat. Both `capacity_est_kwh` (from consumed) and `capacity_est_net_kwh` (consumed minus regen) are stored.

## Upgrading

```bash
git pull
docker compose up -d --build
```

**Upgrading from 0.1.0 or earlier:** daily stats and trips used to be stamped at midnight UTC; they're now stamped at midnight in your `TZ`. Set `TZ` in `.env`, then move the existing points once — otherwise days the poller rewrites show up twice:

```bash
docker compose run --rm poller python migrate_daily_timestamps.py          # dry run: shows what would change
docker compose run --rm poller python migrate_daily_timestamps.py --apply  # do it
```

It's safe to run more than once, and before or after the new poller has started.

**The poller now runs as an unprivileged user (UID 1000)** instead of root. Files an older version wrote to `poller/data/` belong to root, so give them to that user once (the poller stops with this hint if it can't write there):

```bash
docker compose run --rm --user root poller chown -R 1000:1000 /app/data
```

## Running on a Raspberry Pi

This stack runs comfortably on a Raspberry Pi 4 (4GB+, 64-bit OS). A few things worth knowing:

- **You need the 64-bit OS.** Run `uname -m` — it must print `aarch64`. InfluxDB 2.x has no maintained image for 32-bit ARM. Reflash with Raspberry Pi OS (64-bit) or Ubuntu Server 24.04 LTS (arm64) if needed.
- **Install Docker:**
  ```bash
  curl -sSL https://get.docker.com | sh
  sudo usermod -aG docker $USER   # log out/in afterward
  sudo apt install -y docker-compose-plugin
  ```
- **RAM**: comfortable on 4GB/8GB models; a 2GB Pi may struggle once Grafana is actively rendering.
- **SD card wear**: InfluxDB writes fairly often. For long-term unattended use, consider pointing the `influxdb-data` volume at a USB SSD instead of the SD card.
- **If containers exit with code 159** (`SIGSYS`): this is a known seccomp/kernel interaction on some Pi kernels, not a bug in this project. `docker-compose.yml` already sets `security_opt: seccomp:unconfined` on the affected services to work around it.

## Known limitations

- **Per-trip energy (kWh used/regenerated on a single trip)** isn't reliably exposed by the underlying API — only distance, speed, and time per trip. Energy is available at daily resolution instead (see the "Daily Energy Breakdown" panels).
- **`power_consumption_30d` (the 30-day rolling efficiency figure) is a Europe-only feature** of the underlying API, per its own documentation — it may not populate for US/CA accounts.
- **Lifetime cumulative energy counters** have been reported by some users to show unit/scaling oddities on certain cars — treat them as directional rather than exact.
- Some fields (energy breakdown, charge limits, departure schedule) vary by brand/region/car generation. Run `dump_fields.py` (see Quick Start) if a panel ever shows unexpected empty data — it'll tell you plainly whether a field is missing for your account rather than failing silently.

## Ideas for extending this

- **Cost tracking**: multiply daily `consumed_kwh` by your electricity tariff.
- **Alerting**: a Grafana alert if the 12V battery % drops below a threshold, or if SoC hasn't moved in N days (parked-and-forgotten / dead 12V risk).

## Project layout

```
docker-compose.yml
.env.example
poller/
  Dockerfile
  requirements.txt
  common.py           # env loading, region/brand mapping, VehicleManager setup
  influx_writer.py     # InfluxDB write helper
  dump_fields.py            # run once - dumps your account's raw field names
  main.py               # scheduler: status + trip + energy + weather polling
  vehicle_fields.py     # pure helpers turning API values into dashboard fields
  weather.py            # Open-Meteo client: daily weather and hourly temperature
  charge_forecast.py    # charging forecast: usual daily distance x temperature-based efficiency
  battery_health.py     # battery degradation (state of health) estimates
  tests/                # pytest suite for the helpers above
  migrate_daily_timestamps.py  # one-time upgrade: daily points to local midnight
grafana/
  provisioning/
    datasources/datasource.yml
    dashboards/dashboards.yml
  dashboards/ioniq5-overview.json
```

## Contributing

Issues and pull requests are welcome — especially reports of field names that differ for your brand/region/car generation, since that's the hardest thing to test without a wide range of accounts.

### Versioning and releases

This project follows [Semantic Versioning](https://semver.org/). Releases are automated with [release-please](https://github.com/googleapis/release-please): it reads [Conventional Commit](https://www.conventionalcommits.org/) messages on `main`, keeps an open release PR that bumps the version and updates `CHANGELOG.md`, and tags `vX.Y.Z` plus a GitHub release when that PR is merged.

Use these prefixes in commit messages (or in PR titles, when squash-merging):

| Prefix | Example | Version bump (while < 1.0.0) |
|---|---|---|
| `fix:` | `fix: write lifetime energy counters` | patch |
| `feat:` | `feat: poll outside temperature` | minor |
| `feat!:` or a `BREAKING CHANGE:` footer | `feat!: rename energy_daily fields` | minor (major from 1.0.0) |
| `chore:`, `docs:`, `ci:`, `refactor:`, `test:` | `docs: clarify Pi setup` | none |

The poller logs its version on startup, so `docker compose logs poller` shows which release is running.

## License

No license file is currently included in this repository, which means default copyright applies (all rights reserved) even though the source is public. If you'd like to reuse or modify this project, please open an issue first, or add a license of your choosing before republishing.
