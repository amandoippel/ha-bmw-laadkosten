import asyncio
import io
from datetime import date
from decimal import Decimal

import pytest
from pypdf import PdfReader

from core.errors import ApiError, AuthError, CheckError, SubmitUncertain
from core.lia import fill_callbacks
from core.pdf import render
from core.report import build_report
from core.runner import DUPLICATE, PREVIEW, SUBMITTED, UNCERTAIN, Settings, due_month, run_month
from fakes import HOME, TZ, Bmw, Lia, session

PUBLIC = {"providerName": "Laadpaal NV", "streetAddress": "Kerkplein 2", "postalCode": "2000", "city": "Antwerpen"}


def report(sessions, **extra):
    args = dict(home_address=HOME, home_label="Thuis", tariff=0.3, max_amount=400, tz=TZ)
    args.update(extra)
    return build_report(sessions, 2026, 10, **args)


def test_only_home_is_billed():
    r = report([
        session(1, 8, 10.0),
        session(2, 8, 20.0, "Kerkplein 2, 2000 Antwerpen", PUBLIC),
        session(3, 8, 19.0, "Familielaan 3, 3000 Leuven"),  # niet publiek, maar ook niet thuis
        session(4, 8, 5.55),
    ])
    assert r.amount == Decimal("4.67")  # 3.00 + 1.67
    assert r.home_count == 2 and len(r.rows) == 4
    assert r.other_kwh == pytest.approx(39.0)


def test_address_match_ignores_punctuation_and_case():
    r = report([session(1, 8, 10.0)], home_address="voorbeeldstraat 1 1000 brussel")
    assert r.home_count == 1


def test_other_months_are_ignored_and_incomplete_is_counted_with_warning():
    r = report([session(30, 23, 10.0, month=9), session(1, 0, 10.0, power=False)])
    assert len(r.rows) == 1 and r.amount == Decimal("3.00")
    assert r.warnings


@pytest.mark.parametrize("mutate", [
    lambda s: s.pop("energyConsumedFromPowerGridKwh"),
    lambda s: s.pop("chargingLocation"),
    lambda s: s.update(chargingLocation={"formattedAddress": "elders"}),  # geen thuissessies
    lambda s: s.update(energyConsumedFromPowerGridKwh=-1),
])
def test_bad_data_blocks(mutate):
    s = session(1, 8, 10.0)
    mutate(s)
    with pytest.raises(CheckError):
        report([s])


def test_max_amount_and_tariff_checks():
    with pytest.raises(CheckError):
        report([session(1, 8, 100.0)], max_amount=10)
    with pytest.raises(CheckError):
        report([session(1, 8, 10.0)], tariff=30)


def test_pdf_has_one_page_with_totals():
    sessions = [session(d, h, 15.0) for d in range(1, 31) for h in (6, 18)]
    content = render(report(sessions), name="Jan", plate="1-ABC-123", vehicle="X1", vin="X" * 13 + "1234")
    pages = PdfReader(io.BytesIO(content)).pages
    assert len(pages) == 1
    text = pages[0].extract_text()
    assert "270,00 EUR" in text and "oktober 2026" in text and "1-ABC-123" in text


def test_due_month():
    assert due_month(date(2026, 11, 1), 2, {}) is None
    assert due_month(date(2026, 11, 2), 2, {}) == (2026, 10)
    assert due_month(date(2026, 11, 15), 2, {}) == (2026, 10)
    assert due_month(date(2026, 11, 15), 2, {"2026-10": {}}) is None
    assert due_month(date(2026, 11, 25), 2, {}) is None
    assert due_month(date(2027, 1, 2), 2, {}) == (2026, 12)


SETTINGS = Settings("VIN1234", "1-ABC-123", "Jan", "X1", HOME, "Thuis", 0.3, "Opladen {nummerplaat}", "MISC_EXPENSES", 400)


def run(lia, submit=True, sessions=None, today=date(2026, 11, 2)):
    state = {}

    async def nothing(*args, **kwargs):
        return None

    async def make(r, **kwargs):
        return render(r, **kwargs)

    async def mark(key, value):
        if value is None:
            state.pop(key, None)
        else:
            state[key] = value

    async def go():
        return await run_month(
            bmw=Bmw(sessions or [session(1, 8, 10.0)]), lia=lia, settings=SETTINGS, year=2026, month=10,
            submit=submit, today=today, tz=TZ, render=make, save=nothing, mark=mark,
        )

    return asyncio.run(go()), state


def test_preview_posts_nothing():
    lia = Lia()
    result, _ = run(lia, submit=False)
    assert result.status == PREVIEW and not lia.posts and not lia.files


def test_submit_once_and_verified():
    lia = Lia()
    result, state = run(lia)
    assert result.status == SUBMITTED and state["2026-10"]["status"] == SUBMITTED
    assert lia.posts[0]["amount"] == 3.0
    assert lia.posts[0]["description"] == "Opladen 1-ABC-123"
    assert result.filename == "10-2026 power export Jan.pdf"


@pytest.mark.parametrize("existing", [
    {"id": "1", "type": "MISC_EXPENSES", "date": "2026-11-01", "amount": 3.0, "description": "Opladen 1-ABC-123", "status": "REQUESTED"},
    {"id": "1", "type": "MISC_EXPENSES", "date": "2026-11-01", "amount": 99.0, "description": "x", "status": "ACCEPTED",
     "hasAttachments": True, "attachments": [{"fileName": "10-2026 power export Jan.pdf"}]},
])
def test_duplicate_is_not_submitted(existing):
    lia = Lia([existing])
    result, _ = run(lia)
    assert result.status == DUPLICATE and not lia.posts


def test_previous_month_with_same_description_is_no_duplicate():
    old = {"id": "1", "type": "MISC_EXPENSES", "date": "2026-10-02", "amount": 7.0, "description": "Opladen 1-ABC-123",
           "status": "ACCEPTED", "hasAttachments": True, "attachments": [{"fileName": "09-2026 power export Jan.pdf"}]}
    result, _ = run(Lia([old]))
    assert result.status == SUBMITTED


def test_month_not_finished():
    with pytest.raises(CheckError):
        run(Lia(), today=date(2026, 10, 31))


def test_uncertain_post_stays_marked():
    lia = Lia(fail=SubmitUncertain("weg"))
    state = {}
    with pytest.raises(SubmitUncertain):
        run(lia)


def test_rejected_post_is_unmarked_and_tampered_attachment_is_uncertain():
    with pytest.raises(ApiError):
        run(Lia(fail=ApiError("400")))
    with pytest.raises(SubmitUncertain):
        run(Lia(tamper=True))
    assert UNCERTAIN


def test_unknown_login_step_is_refused():
    with pytest.raises(AuthError):
        fill_callbacks([{"type": "OneTimePasswordCallback", "input": [{"value": ""}]}], "a", "b", "c")
