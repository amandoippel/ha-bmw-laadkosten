"""Verzonnen gegevens; niets hiervan is echt."""
from datetime import datetime
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Europe/Brussels")
HOME = "Voorbeeldstraat 1, 1000 Brussel"


def session(day, hour, kwh, address=HOME, public=None, month=10, power=True):
    start = int(datetime(2026, month, day, hour, 0, tzinfo=TZ).timestamp())
    block = {"startTime": start, "endTime": start + 3600}
    if power:
        block["averagePowerGridKw"] = 3.6
    return {
        "startTime": start, "endTime": start + 7200, "totalChargingDurationSec": 7200,
        "energyConsumedFromPowerGridKwh": kwh, "displayedStartSoc": 10, "displayedSoc": 100,
        "mileage": 12345, "mileageUnits": "MileageUnits.KM", "chargingBlocks": [block],
        "chargingLocation": {"formattedAddress": address},
        "publicChargingPoint": {"potentialChargingPointMatches": [public]} if public else {},
    }


class Bmw:
    def __init__(self, sessions):
        self.sessions = sessions

    async def charging_sessions(self, vin, start, end):
        return self.sessions


class Lia:
    def __init__(self, existing=(), fail=None, tamper=False):
        self.existing, self.fail, self.tamper = list(existing), fail, tamper
        self.posts, self.files = [], {}

    async def login(self):
        pass

    async def user_details(self):
        return {"userId": "u"}

    async def workspaces(self, user):
        return [{"id": {"type": "EMPLOYEE", "liantisId": "werkgever"}}]

    async def employer_context(self, user, employer):
        return {"userEmployeeDetails": {"employeeId": "werknemer"}}

    async def expense_types(self, employer):
        return ["MISC_EXPENSES"]

    async def expenses(self, employee):
        return self.existing

    async def expense(self, ident):
        for item in self.existing:
            if item["id"] == ident:
                return item
        payload = self.posts[-1]
        return {"amount": payload["amount"], "type": payload["type"], "attachments": [{"id": "a1"}]}

    async def upload(self, name, content):
        self.files["a1"] = content
        return "a1"

    async def create_expense(self, payload):
        if self.fail:
            raise self.fail
        self.posts.append(payload)
        return {"id": "nieuw"}

    async def attachment(self, expense, attachment):
        return b"anders" if self.tamper else self.files[attachment]
