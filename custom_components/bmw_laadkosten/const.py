"""Constanten."""
DOMAIN = "bmw_laadkosten"
PLATFORMS = ["sensor", "button"]

CONF_BMW_CLIENT_ID = "bmw_client_id"
CONF_BMW_TOKENS = "bmw_tokens"
CONF_VIN = "vin"
CONF_LIA_USERNAME = "lia_username"
CONF_LIA_PASSWORD = "lia_password"
CONF_PLATE = "license_plate"
CONF_NAME = "employee_name"
CONF_VEHICLE = "vehicle_name"
CONF_HOME_ADDRESS = "home_address"
CONF_HOME_LABEL = "home_label"
CONF_TARIFF = "tariff"
CONF_RUN_DAY = "run_day"
CONF_RUN_TIME = "run_time"
CONF_DESCRIPTION = "description"
CONF_EXPENSE_TYPE = "expense_type"
CONF_AUTO_SUBMIT = "auto_submit"
CONF_NOTIFY = "notify_service"
CONF_MAX_AMOUNT = "max_amount"

DEFAULT_RUN_DAY = 2
DEFAULT_RUN_TIME = "09:00:00"
DEFAULT_DESCRIPTION = "Opladen {nummerplaat}"
DEFAULT_EXPENSE_TYPE = "MISC_EXPENSES"
DEFAULT_MAX_AMOUNT = 400.0
# Zoveel dagen na de run-dag blijft de integratie dagelijks opnieuw proberen.
RETRY_DAYS = 20
