"""Laadsessies -> rapport. Enkel thuisladen wordt aangerekend."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from zoneinfo import ZoneInfo

from .errors import CheckError

MONTHS = "januari februari maart april mei juni juli augustus september oktober november december".split()
ENERGY = "energyConsumedFromPowerGridKwh"


@dataclass
class Row:
    start: str
    end: str
    mileage: str
    soc_start: int
    soc_end: int
    location: str
    address: str
    home: bool
    kwh: float
    cost: Decimal | None
    duration: str
    incomplete: bool


@dataclass
class Report:
    year: int
    month: int
    rows: list[Row]
    tariff: Decimal
    home_kwh: float = 0.0
    other_kwh: float = 0.0
    amount: Decimal = Decimal("0")
    warnings: list[str] = field(default_factory=list)

    @property
    def title(self) -> str:
        return f"{MONTHS[self.month - 1]} {self.year}"

    @property
    def home_count(self) -> int:
        return sum(row.home for row in self.rows)


def money(value: Decimal) -> str:
    return f"{value:.2f}".replace(".", ",")


def normalize(address: str | None) -> str:
    return re.sub(r"[^a-z0-9à-ÿ]", "", (address or "").lower())


def month_bounds(year: int, month: int, tz: ZoneInfo) -> tuple[datetime, datetime]:
    start = datetime(year, month, 1, tzinfo=tz)
    nxt = datetime(year + month // 12, month % 12 + 1, 1, tzinfo=tz)
    return start, nxt


def _duration(seconds: int) -> str:
    hours, minutes = divmod(round(seconds / 60), 60)
    return f"{hours}u {minutes:02d}min" if hours else f"{minutes} min"


def _place(session: dict) -> tuple[str, str]:
    matches = (session.get("publicChargingPoint") or {}).get("potentialChargingPointMatches") or []
    if matches:
        point = matches[0]
        address = " ".join(str(point.get(k, "")) for k in ("streetAddress", "postalCode", "city"))
        return point.get("providerName") or "Publiek laadpunt", address.strip()
    return "Andere locatie", (session.get("chargingLocation") or {}).get("formattedAddress") or "onbekend"


def build_report(
    sessions: list[dict],
    year: int,
    month: int,
    *,
    home_address: str,
    home_label: str,
    tariff: float,
    max_amount: float,
    tz: ZoneInfo,
) -> Report:
    """Gooit CheckError zodra de gegevens niet betrouwbaar genoeg zijn om in te dienen."""
    rate = Decimal(str(tariff))
    if not Decimal("0.05") <= rate <= Decimal("1.5"):
        raise CheckError(f"Tarief {tariff} EUR/kWh is niet geloofwaardig.")
    if not normalize(home_address):
        raise CheckError("Er is geen thuisadres ingesteld.")
    start, end = month_bounds(year, month, tz)
    report = Report(year, month, [], rate)
    selected: dict[int, dict] = {}
    for session in sessions:
        if "startTime" not in session or "endTime" not in session:
            raise CheckError("Een laadsessie mist start- of eindtijd.")
        if start.timestamp() <= session["startTime"] < end.timestamp():
            selected[session["startTime"]] = session
    if not selected:
        raise CheckError(f"Geen laadsessies gevonden in {report.title}.")

    def when(epoch: int) -> str:
        moment = datetime.fromtimestamp(epoch, tz)
        return f"{moment.day}/{moment:%m/%Y %H:%M}"

    for key in sorted(selected, reverse=True):
        session = selected[key]
        label = when(key)
        energy = session.get(ENERGY)
        if energy is None or energy < 0 or energy > 200:
            raise CheckError(f"Sessie van {label} heeft geen geldige hoeveelheid energie.")
        location = (session.get("chargingLocation") or {}).get("formattedAddress")
        public = (session.get("publicChargingPoint") or {}).get("potentialChargingPointMatches")
        if not location and not public:
            raise CheckError(f"Sessie van {label} heeft geen locatie; thuisladen is niet te bepalen.")
        home = normalize(location) == normalize(home_address)
        incomplete = any("averagePowerGridKw" not in block for block in session.get("chargingBlocks") or [])
        cost = None
        if home:
            cost = (Decimal(str(energy)) * rate).quantize(Decimal("0.01"), ROUND_HALF_UP)
            report.amount += cost
            report.home_kwh += energy
            name, address = home_label, home_address
            if incomplete:
                report.warnings.append(f"Sessie van {label} heeft onvolledige meetgegevens (wel meegeteld).")
        else:
            report.other_kwh += energy
            name, address = _place(session)
        mileage = session.get("mileage")
        unit = "mi" if str(session.get("mileageUnits", "")).endswith("MI") else "km"
        report.rows.append(
            Row(
                start=label,
                end=when(session["endTime"]),
                mileage="--" if mileage is None else f"{mileage:,}".replace(",", ".") + f" {unit}",
                soc_start=session.get("displayedStartSoc", 0),
                soc_end=session.get("displayedSoc", 0),
                location=name,
                address=address,
                home=home,
                kwh=energy,
                cost=cost,
                duration=_duration(session.get("totalChargingDurationSec", 0)),
                incomplete=incomplete,
            )
        )
    if not report.home_count or report.amount <= 0:
        raise CheckError(f"Geen thuislaadsessies in {report.title}. Klopt het thuisadres?")
    if report.amount > Decimal(str(max_amount)):
        raise CheckError(
            f"Bedrag {money(report.amount)} EUR is hoger dan je maximum van {max_amount:.2f} EUR."
        )
    return report
