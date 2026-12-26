"""Constants for the Jullix integration."""

DOMAIN = "jullix"

# Platform API
API_BASE_URL = "https://mijn.jullix.be"
API_PATH_INSTALLATIONS = "/api/v1/installation/all"
API_PATH_INSTALLATION = "/api/v1/installation/{install_id}"
API_PATH_POWER_SUMMARY = "/api/v1/actual/{install_id}/summary/power"
API_PATH_ACTUAL_DETAIL = "/api/v1/actual/{install_id}/detail/{detail_type}"
API_PATH_ACTUAL_METERING = "/api/v1/actual/{install_id}/detail/metering"
API_PATH_CHARGERS = "/api/v1/charger/installation/{install_id}/all"
API_PATH_CHARGER_STATUS = "/api/v1/charger/{mac}/status"
API_PATH_CHARGER_CONTROL = "/api/v1/charger/{mac}/control"
API_PATH_PLUGS = "/api/v1/plug/installation/{install_id}/all"
API_PATH_PLUG_CONTROL = "/api/v1/plug/{mac}/control"
API_PATH_PLUG_ENERGY = "/api/v1/plug/{mac}/energy/{year}/{month}/{day}"
API_PATH_PLUG_POWER = "/api/v1/plug/{mac}/power/{year}/{month}/{day}"
API_PATH_HISTORY_PLUG_ENERGY = "/api/v1/history/recent/{install_id}/plug/energy/{year}/{month}/{day}"
API_PATH_HISTORY_PLUG_POWER = "/api/v1/history/recent/{install_id}/plug/power/{year}/{month}/{day}"
API_PATH_HISTORY_BATTERY_ENERGY = (
    "/api/v1/history/recent/{install_id}/battery/energy/{year}/{month}/{day}"
)
API_PATH_COST_SAVINGS = "/api/v1/cost/savings/{install_id}"
API_PATH_COST_TOTAL = "/api/v1/cost/total/{install_id}/{year}/{month}"
API_PATH_COST_HOURLY_PRICE = "/api/v1/cost/hourly/price/{install_id}/{year}/{month}/{day}"
API_PATH_ALGORITHM_SETTINGS = "/api/v1/algorithm/settings/{install_id}"
API_PATH_ALGORITHM_FORCE = "/api/v1/algorithm/force/command/{install_id}"
API_PATH_ALGORITHM_OPTI = "/api/v1/algorithm/opti/{install_id}"
API_PATH_ALGORITHM_OVERVIEW = "/api/v1/algorithm/overview/{install_id}"
API_PATH_ALGORITHM_RESULTS = "/api/v1/algorithm/results/{install_id}"
API_PATH_ALGORITHM_USAGE = "/api/v1/algorithm/usage/{install_id}"
API_PATH_ALGORITHM_PVPREDICT = "/api/v1/algorithm/pvpredict/{install_id}"
API_PATH_ALGORITHM_RUN_HOURLY = "/api/v1/algorithm/run-hourly/{install_id}"
API_PATH_CHARGERSESSION_INSTALLATION = "/api/v1/chargersession/installation/{install_id}"
API_PATH_CHARGERSESSION_ASSIGN = "/api/v1/chargersession/assign"
API_PATH_CHARGER_CARS = "/api/v1/charger/{mac}/car/app"
API_PATH_CAPTAR_SUMMARY = "/api/v1/actual/{install_id}/summary/captar"
API_PATH_ALGORITHM_MODE = "/api/v1/algorithm/mode/{install_id}"
API_PATH_CAR_BLOCK = "/api/v1/car/{car_id}/block"
API_PATH_TARIFF = "/api/v1/tariff/{install_id}"
API_PATH_WEATHER_FORECAST = "/api/v1/weather/forecast/{install_id}"
API_PATH_WEATHER_ALARM = "/api/v1/weather/alarm/{install_id}/current"
API_PATH_STATISTICS_ENERGY_DAILY = "/api/v1/statistics/energy/{install_id}/daily"
API_PATH_STATISTICS_ENERGY_MONTHLY = "/api/v1/statistics/energy/{install_id}/monthly"
API_PATH_STATISTICS_ENERGY_YEARLY = "/api/v1/statistics/energy/{install_id}/yearly"
API_PATH_CHARGER_ENERGIES = "/api/v1/charger/{mac}/energies/{year}/{month}/{day}"
API_PATH_CHARGER_EVENTS = "/api/v1/charger/{mac}/events"

# API returns power in kW; we convert to W for Home Assistant compatibility
API_POWER_IN_KW = True

# Jullix-Direct (local)
LOCAL_EMS_ENDPOINTS = ["meter", "solar", "battery", "charger", "plug"]
LOCAL_DEFAULT_HOST = "jullix.local"

# Config
DEFAULT_SCAN_INTERVAL = 60  # seconds
MIN_SCAN_INTERVAL = 30
MAX_SCAN_INTERVAL = 300

# Config flow
CONF_API_TOKEN = "api_token"
CONF_INSTALL_IDS = "install_ids"
CONF_LOCAL_HOST = "local_host"

# Options (keys stored in config_entry.options)
OPTION_SCAN_INTERVAL = "update_interval"
OPTION_ENABLE_COST = "enable_cost"
OPTION_ENABLE_STATISTICS = "enable_statistics"
OPTION_ENABLE_CHARGER_CONTROL = "enable_charger_control"
OPTION_ENABLE_PLUG_CONTROL = "enable_plug_control"
OPTION_USE_LOCAL = "use_local"
OPTION_ENABLE_INSIGHTS = "enable_insights"
OPTION_ENABLE_EVENTS = "enable_events"
OPTION_ENABLE_ADAPTIVE_POLLING = "enable_adaptive_polling"
OPTION_ENABLE_CHARGER_SESSION = "enable_charger_session"
OPTION_ENABLE_SESSION_HISTORY = "enable_session_history"
OPTION_ENABLE_CENSUS = "enable_census"

# Install census (shared DryTrix receiver; same URL as TimeTracker)
CENSUS_URL = "https://analytics.timetracker.drytrix.com"
CENSUS_APP = "jullix"
CENSUS_SCHEMA_VERSION = 3
CENSUS_EVENTS = frozenset({"first_seen", "heartbeat", "upgraded", "goodbye"})
CENSUS_FEATURES = (
    "cost",
    "statistics",
    "charger_control",
    "plug_control",
    "insights",
    "events",
    "adaptive_polling",
    "charger_session",
    "session_history",
)
CENSUS_FEATURES_SET = frozenset(CENSUS_FEATURES)
CENSUS_DIMS_KEYS = frozenset(
    {
        "site_count_bucket",
        "use_local",
        "ha_version",
        "features",
        "has_battery",
        "has_charger",
        "has_solar",
    }
)
CENSUS_TOP_LEVEL_KEYS = frozenset(
    {
        "schema_version",
        "app",
        "install_id",
        "event",
        "app_version",
        "install_method",
        "platform",
        "architecture",
        "release_channel",
        "locale",
        "previous_version",
        "dims",
    }
)

# Aliases used by coordinator and __init__ (same option key).
CONF_UPDATE_INTERVAL = OPTION_SCAN_INTERVAL
DEFAULT_UPDATE_INTERVAL = DEFAULT_SCAN_INTERVAL

# Custom event bus type (automation: event type = jullix_event).
EVENT_JULLIX = "jullix_event"

# Event / heuristic thresholds (watts / SoC / consecutive polls).
CHARGER_ACTIVE_POWER_W = 400.0
CHARGER_IDLE_POWER_W = 150.0
GRID_OUTAGE_IMPORT_THRESHOLD_W = 300.0
GRID_OUTAGE_IDLE_W = 80.0
GRID_OUTAGE_CONSECUTIVE_POLLS = 2
BATTERY_SOC_FULL_PCT = 95.0
BATTERY_SOC_EMPTY_PCT = 10.0
ADAPTIVE_ACTIVE_GRID_ABS_W = 1500.0
ADAPTIVE_ACTIVE_BATTERY_ABS_W = 350.0
ADAPTIVE_FAST_POLL_SECONDS = 30
