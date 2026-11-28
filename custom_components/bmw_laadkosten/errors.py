"""Fouten. Elke fout draagt een leesbare Nederlandse boodschap (zonder geheimen)."""


class LaadkostenError(Exception):
    """Basisfout."""


class AuthError(LaadkostenError):
    """Aanmelden mislukt of koppeling verlopen: de gebruiker moet iets doen."""


class ApiError(LaadkostenError):
    """BMW of Liantis antwoordde niet zoals verwacht (vaak tijdelijk)."""


class CheckError(LaadkostenError):
    """Een veiligheidscontrole faalde: er wordt niets ingediend."""


class SubmitUncertain(LaadkostenError):
    """Het is onzeker of de aangifte is aangekomen: nooit blind opnieuw versturen."""
