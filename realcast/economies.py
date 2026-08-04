"""The 40 largest economies — the target set for the fleet.

Ordered by 2024 nominal GDP. `iso3` is the World Bank key; `iso2` is what most
IMF/OECD/Eurostat series codes key on; `currency` is the ISO-4217 code of the
local currency every series for that country must be denominated in.

This list is the single source of truth for fleet membership. A country having
an entry here does not mean it has a config yet — `realcast status` reports
which of the 40 are buildable.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Economy:
    iso3: str
    iso2: str
    name: str
    currency: str


ECONOMIES: tuple[Economy, ...] = (
    Economy("USA", "US", "United States", "USD"),
    Economy("CHN", "CN", "China", "CNY"),
    Economy("DEU", "DE", "Germany", "EUR"),
    Economy("JPN", "JP", "Japan", "JPY"),
    Economy("IND", "IN", "India", "INR"),
    Economy("GBR", "GB", "United Kingdom", "GBP"),
    Economy("FRA", "FR", "France", "EUR"),
    Economy("ITA", "IT", "Italy", "EUR"),
    Economy("BRA", "BR", "Brazil", "BRL"),
    Economy("CAN", "CA", "Canada", "CAD"),
    Economy("RUS", "RU", "Russia", "RUB"),
    Economy("MEX", "MX", "Mexico", "MXN"),
    Economy("AUS", "AU", "Australia", "AUD"),
    Economy("KOR", "KR", "South Korea", "KRW"),
    Economy("ESP", "ES", "Spain", "EUR"),
    Economy("IDN", "ID", "Indonesia", "IDR"),
    Economy("NLD", "NL", "Netherlands", "EUR"),
    Economy("TUR", "TR", "Turkey", "TRY"),
    Economy("SAU", "SA", "Saudi Arabia", "SAR"),
    Economy("CHE", "CH", "Switzerland", "CHF"),
    Economy("POL", "PL", "Poland", "PLN"),
    Economy("BEL", "BE", "Belgium", "EUR"),
    Economy("ARG", "AR", "Argentina", "ARS"),
    Economy("SWE", "SE", "Sweden", "SEK"),
    Economy("IRL", "IE", "Ireland", "EUR"),
    Economy("ARE", "AE", "United Arab Emirates", "AED"),
    Economy("ISR", "IL", "Israel", "ILS"),
    Economy("NOR", "NO", "Norway", "NOK"),
    Economy("AUT", "AT", "Austria", "EUR"),
    Economy("SGP", "SG", "Singapore", "SGD"),
    Economy("THA", "TH", "Thailand", "THB"),
    Economy("VNM", "VN", "Vietnam", "VND"),
    Economy("MYS", "MY", "Malaysia", "MYR"),
    Economy("ZAF", "ZA", "South Africa", "ZAR"),
    Economy("PHL", "PH", "Philippines", "PHP"),
    Economy("DNK", "DK", "Denmark", "DKK"),
    Economy("EGY", "EG", "Egypt", "EGP"),
    Economy("NGA", "NG", "Nigeria", "NGN"),
    Economy("BGD", "BD", "Bangladesh", "BDT"),
    Economy("CHL", "CL", "Chile", "CLP"),
)

BY_ISO3: dict[str, Economy] = {e.iso3: e for e in ECONOMIES}
BY_ISO2: dict[str, Economy] = {e.iso2: e for e in ECONOMIES}


def lookup(key: str) -> Economy:
    """Resolve an economy by iso3, iso2, or name (case-insensitive)."""
    k = key.strip()
    if k.upper() in BY_ISO3:
        return BY_ISO3[k.upper()]
    if k.upper() in BY_ISO2:
        return BY_ISO2[k.upper()]
    for e in ECONOMIES:
        if e.name.lower() == k.lower():
            return e
    raise KeyError(
        f"{key!r} is not one of the 40 tracked economies. "
        f"Known iso3 codes: {', '.join(sorted(BY_ISO3))}"
    )
