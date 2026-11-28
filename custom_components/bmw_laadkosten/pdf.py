"""Rapport -> PDF op 1 A4 (staand). Gebruikt enkel de ingebouwde PDF-lettertypes."""
from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal
from io import BytesIO

from .report import Report, money

COLUMNS = (  # titel, breedte, rechts uitlijnen
    ("Aangesloten", 20, False),
    ("Ontkoppeld", 20, False),
    ("Kilometerstand", 17, True),
    ("Batterij bij aansluiten", 14, True),
    ("Batterij bij ontkoppelen", 14, True),
    ("Laadlocatie", 28, False),
    ("Adres", 36, False),
    ("Energie", 13, True),
    ("Kosten thuisladen", 17, True),
    ("Laadduur", 15, True),
)


def _kwh(value: float) -> str:
    return f"{Decimal(str(value)).quantize(Decimal('0.01'), ROUND_HALF_UP)} kWh".replace(".", ",")


def render(report: Report, *, name: str, plate: str, vehicle: str, vin: str) -> bytes:
    from reportlab.lib.colors import HexColor, black, white
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfbase.pdfmetrics import stringWidth
    from reportlab.pdfgen import canvas

    width, height = A4
    margin, size = 16, 5.2
    usable = width - 2 * margin
    factor = usable / sum(column[1] for column in COLUMNS)
    blue, grey = HexColor("#1F4E79"), HexColor("#E3E3E3")
    buffer = BytesIO()
    page = canvas.Canvas(buffer, pagesize=A4)
    page.setTitle(f"Laadkosten {report.title} {plate}")

    def text(x, y, value, font="Helvetica", points=size, color=black, right=False):
        page.setFont(font, points)
        page.setFillColor(color)
        (page.drawRightString if right else page.drawString)(x, y, value)

    def fit(value, font, space):
        if stringWidth(value, font, size) <= space:
            return value
        while value and stringWidth(value + "…", font, size) > space:
            value = value[:-1]
        return value + "…"

    def wrap(value, font, space, lines=2):
        result, current = [], ""
        for word in value.split():
            candidate = f"{current} {word}".strip()
            if current and stringWidth(candidate, font, size) > space:
                result.append(current)
                current = word
            else:
                current = candidate
        result.append(current)
        if len(result) > lines:
            result = result[: lines - 1] + [" ".join(result[lines - 1 :])]
        return [fit(line, font, space) for line in result]

    y = height - margin - 48
    page.setFillColor(blue)
    page.rect(margin, y, usable, 48, stroke=0, fill=1)
    text(margin + 10, y + 31, f"Laadkosten thuisladen - {report.title}", "Helvetica-Bold", 13, white)
    text(margin + 10, y + 18, " | ".join(p for p in (name, plate, vehicle, f"VIN ...{vin[-4:]}") if p), "Helvetica", 7, white)
    text(margin + 10, y + 7, "Automatisch samengesteld uit de voertuiggegevens van BMW CarData", "Helvetica", 6, white)
    y -= 22
    totals = (
        ("Thuis geladen", _kwh(report.home_kwh)),
        ("Tarief", f"{report.tariff} EUR/kWh".replace(".", ",")),
        ("Te vergoeden", f"{money(report.amount)} EUR"),
    )
    for index, (label, value) in enumerate(totals):
        x = margin + index * usable / 3
        text(x, y + 9, label, "Helvetica", 6)
        text(x, y - 2, value, "Helvetica-Bold", 11)
    y -= 14
    text(margin, y, f"{len(report.rows)} sessies, waarvan {report.home_count} thuis. Elders geladen ({_kwh(report.other_kwh)}) wordt niet aangerekend.", "Helvetica", 6)
    y -= 6

    header_height = 20
    notes = 30
    row_height = min(16.0, (y - header_height - margin - notes) / max(len(report.rows), 1))
    if row_height < 7:
        size = 4.4

    def draw(y, h, values, fill, font, color, header=False):
        x = margin
        for (_title, column, right), value in zip(COLUMNS, values):
            w = column * factor
            page.setFillColor(fill)
            page.setStrokeColor(black)
            page.setLineWidth(0.3)
            page.rect(x, y, w, h, stroke=1, fill=1)
            max_lines = 2 if h >= 2 * size + 1 else 1
            lines = wrap(value, font, w - 3, max_lines)
            ty = y + h / 2 + (len(lines) - 1) * (size / 2 + 0.2) - size * 0.35
            for line in lines:
                if right and not header:
                    text(x + w - 1.5, ty, line, font, size, color, True)
                else:
                    text(x + 1.5, ty, line, font, size, color)
                ty -= size + 0.4
            x += w

    y -= header_height
    draw(y, header_height, [c[0] for c in COLUMNS], blue, "Helvetica-Bold", white, header=True)
    for index, row in enumerate(report.rows):
        y -= row_height
        values = [
            row.start, row.end, row.mileage, f"{row.soc_start}%", f"{row.soc_end}%",
            row.location + (" *" if row.incomplete else ""), row.address, _kwh(row.kwh),
            "--" if row.cost is None else f"{money(row.cost)} EUR", row.duration,
        ]
        draw(y, row_height, values, grey if index % 2 == 0 else white, "Helvetica", black)
    y -= 10
    text(margin, y, "De hoeveelheden zijn door het voertuig gerapporteerde waarden en kunnen afwijken van een gecertificeerde meter.")
    if any(row.incomplete for row in report.rows):
        text(margin, y - 8, "* BMW leverde voor deze sessie onvolledige meetgegevens.")
    page.showPage()
    page.save()
    return buffer.getvalue()
