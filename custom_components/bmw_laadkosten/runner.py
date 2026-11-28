"""De maandelijkse flow, los van Home Assistant. Veiligheid gaat voor gemak."""
from __future__ import annotations

import hashlib
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from .const import RETRY_DAYS
from .errors import ApiError, CheckError, LaadkostenError, SubmitUncertain
from .report import MONTHS, build_report, money, month_bounds

SUBMITTED, PREVIEW, DUPLICATE = "ingediend", "voorbeeld", "al_ingediend"
UNCERTAIN = "onzeker"


@dataclass
class Settings:
    vin: str
    plate: str
    name: str
    vehicle: str
    home_address: str
    home_label: str
    tariff: float
    description: str
    expense_type: str
    max_amount: float


@dataclass
class Result:
    status: str
    month: str
    amount: str
    message: str
    filename: str
    expense_id: str | None = None


def previous_month(today: date) -> tuple[int, int]:
    last = today.replace(day=1) - timedelta(days=1)
    return last.year, last.month


def due_month(today: date, run_day: int, done: dict) -> tuple[int, int] | None:
    """De vorige maand, als die vandaag (nog) automatisch verwerkt moet worden."""
    if not run_day <= today.day <= run_day + RETRY_DAYS:
        return None
    year, month = previous_month(today)
    if f"{year}-{month:02d}" in done:
        return None
    return year, month


def pdf_filename(year: int, month: int, name: str) -> str:
    safe = "".join(c for c in name if c.isalnum() or c in " -_").strip()
    return f"{month:02d}-{year} power export {safe}".strip() + ".pdf"


def mentions_month(text: str, year: int, month: int) -> bool:
    low = text.lower()
    tokens = (f"{month:02d}-{year}", f"{year}-{month:02d}", f"{month:02d}/{year}", f"{MONTHS[month - 1]} {year}")
    return any(token in low for token in tokens)


async def find_duplicate(lia, employee_id: str, settings: Settings, year: int, month: int, amount: Decimal, description: str) -> str | None:
    """Zoekt een bestaande aangifte voor deze maand. Bij leesfouten: exception (dus niet indienen)."""
    _start, end = month_bounds(year, month, ZoneInfo("UTC"))
    for item in await lia.expenses(employee_id):
        if item.get("type") != settings.expense_type or item.get("status") in ("REJECTED", "CANCELLED"):
            continue
        # Aangiftes van voor de betreffende maand kunnen er niet over gaan.
        if str(item.get("date", "")) < f"{year}-{month:02d}-01":
            continue
        same_description = str(item.get("description") or "").strip().lower() == description.strip().lower()
        if same_description and abs(Decimal(str(item.get("amount", 0))) - amount) < Decimal("0.005"):
            return f"zelfde omschrijving en bedrag op {item.get('date')}"
        names = [str(item.get("description") or "")]
        if item.get("hasAttachments"):
            detail = await lia.expense(item["id"])
            names += [str(a.get("fileName", "")) for a in detail.get("attachments") or []]
        if any(mentions_month(n, year, month) for n in names):
            return f"aangifte van {item.get('date')} ({item.get('amount')} EUR) hoort al bij deze maand"
    return None


async def lia_identity(lia) -> tuple[str, str]:
    """(werkgever-ID, werknemer-ID) van de aangemelde gebruiker."""
    user_id = (await lia.user_details())["userId"]
    spaces = [w for w in await lia.workspaces(user_id) if w["id"].get("type") == "EMPLOYEE"]
    if len(spaces) != 1:
        raise CheckError(f"Verwachtte 1 werkgever in Lia, gevonden: {len(spaces)}.")
    employer = spaces[0]["id"]["liantisId"]
    context = await lia.employer_context(user_id, employer)
    return employer, context["userEmployeeDetails"]["employeeId"]


async def run_month(
    *,
    bmw,
    lia,
    settings: Settings,
    year: int,
    month: int,
    submit: bool,
    today: date,
    tz: ZoneInfo,
    render: Callable[..., Awaitable[bytes]],
    save: Callable[[str, bytes], Awaitable[None]],
    mark: Callable[[str, dict], Awaitable[None]],
) -> Result:
    key = f"{year}-{month:02d}"
    start, end = month_bounds(year, month, tz)
    if today < end.date():
        raise CheckError(f"{MONTHS[month - 1]} {year} is nog niet afgelopen.")
    sessions = await bmw.charging_sessions(settings.vin, start, end - timedelta(seconds=1))
    report = build_report(
        sessions, year, month,
        home_address=settings.home_address, home_label=settings.home_label,
        tariff=settings.tariff, max_amount=settings.max_amount, tz=tz,
    )
    content = await render(report, name=settings.name, plate=settings.plate, vehicle=settings.vehicle, vin=settings.vin)
    if not content.startswith(b"%PDF-"):
        raise CheckError("De PDF is niet correct aangemaakt.")
    filename = pdf_filename(year, month, settings.name)
    await save(filename, content)
    amount = money(report.amount)
    description = settings.description.replace("{nummerplaat}", settings.plate).replace("{maand}", report.title)
    summary = (
        f"{report.title}: {amount} EUR, {report.home_kwh:.1f} kWh thuis in {report.home_count} sessies "
        f"(tarief {settings.tariff} EUR/kWh)."
    )
    if report.warnings:
        summary += "\n" + "\n".join(report.warnings)

    # Ook bij een voorbeeld aanmelden en controleren: zo weet je dat indienen zou lukken.
    await lia.login()
    employer, employee = await lia_identity(lia)
    if settings.expense_type not in await lia.expense_types(employer):
        raise CheckError(f"Onkostentype {settings.expense_type} bestaat niet bij je werkgever.")
    found = await find_duplicate(lia, employee, settings, year, month, report.amount, description)
    if found:
        await mark(key, {"status": DUPLICATE, "amount": amount})
        return Result(DUPLICATE, key, amount, f"Niet ingediend: {found}.\n{summary}", filename)
    if not submit:
        return Result(PREVIEW, key, amount, f"Voorbeeld, niets ingediend. {summary}", filename)

    attachment = await lia.upload(filename, content)
    payload = {
        "employeeId": employee,
        "date": today.isoformat(),
        "type": settings.expense_type,
        "description": description,
        "amount": float(report.amount),
        "distance": None,
        "attachmentIds": [attachment],
        "refundStatus": None,
    }
    # Eerst vastleggen dat we versturen: na een crash wordt er niet blind opnieuw ingediend.
    await mark(key, {"status": UNCERTAIN, "amount": amount, "at": datetime.now(tz).isoformat()})
    try:
        created = await lia.create_expense(payload)
    except SubmitUncertain:
        raise
    except ApiError:
        await mark(key, None)  # definitief geweigerd (4xx): later opnieuw proberen mag
        raise
    expense_id = created["id"]
    try:
        detail = await lia.expense(expense_id)
        files = detail.get("attachments") or []
        if (
            Decimal(str(detail.get("amount"))) != report.amount
            or detail.get("type") != settings.expense_type
            or len(files) != 1
        ):
            raise CheckError("de gegevens in Lia wijken af")
        stored = await lia.attachment(expense_id, files[0]["id"])
        if hashlib.sha256(stored).digest() != hashlib.sha256(content).digest():
            raise CheckError("de bijlage in Lia is niet identiek")
    except (LaadkostenError, KeyError, ArithmeticError) as err:
        await mark(key, {"status": UNCERTAIN, "amount": amount, "expense_id": expense_id})
        raise SubmitUncertain(f"Ingediend, maar de controle faalde ({err}). Kijk na in Lia.") from err
    await mark(key, {"status": SUBMITTED, "amount": amount, "expense_id": expense_id})
    return Result(SUBMITTED, key, amount, f"Ingediend en gecontroleerd. {summary}", filename, expense_id)
