"""Cele 27 de state membre ale UE și numele pe care le folosește fiecare sursă pentru ele."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Country:
    code: str  # codul UE: ISO-2, cu excepția EL pentru Grecia
    iso3: str  # codul de autoritate din Cellar
    name_ro: str  # numele afișat
    themis_ro: tuple[str, ...]  # numele pe care le întoarce API-ul registrului Comisiei cu langCode=RO


EU27 = [
    Country("AT", "AUT", "Austria", ("Austria",)),
    Country("BE", "BEL", "Belgia", ("Belgia",)),
    Country("BG", "BGR", "Bulgaria", ("Bulgaria",)),
    Country("CY", "CYP", "Cipru", ("Cipru",)),
    Country("CZ", "CZE", "Cehia", ("Republica Cehă", "Cehia")),
    Country("DE", "DEU", "Germania", ("Germania",)),
    Country("DK", "DNK", "Danemarca", ("Danemarca",)),
    Country("EE", "EST", "Estonia", ("Estonia",)),
    Country("EL", "GRC", "Grecia", ("Grecia",)),
    Country("ES", "ESP", "Spania", ("Spania",)),
    Country("FI", "FIN", "Finlanda", ("Finlanda",)),
    Country("FR", "FRA", "Franța", ("Franța",)),
    Country("HR", "HRV", "Croația", ("Croația",)),
    Country("HU", "HUN", "Ungaria", ("Ungaria",)),
    Country("IE", "IRL", "Irlanda", ("Irlanda",)),
    Country("IT", "ITA", "Italia", ("Italia",)),
    Country("LT", "LTU", "Lituania", ("Lituania",)),
    Country("LU", "LUX", "Luxemburg", ("Luxemburg",)),
    Country("LV", "LVA", "Letonia", ("Letonia",)),
    Country("MT", "MLT", "Malta", ("Malta",)),
    Country("NL", "NLD", "Țările de Jos", ("Țările de Jos",)),
    Country("PL", "POL", "Polonia", ("Polonia",)),
    Country("PT", "PRT", "Portugalia", ("Portugalia",)),
    Country("RO", "ROU", "România", ("România",)),
    Country("SE", "SWE", "Suedia", ("Suedia",)),
    Country("SI", "SVN", "Slovenia", ("Slovenia",)),
    Country("SK", "SVK", "Slovacia", ("Slovacia",)),
]

BY_CODE = {c.code: c for c in EU27}
BY_ISO3 = {c.iso3: c for c in EU27}
BY_THEMIS_RO = {name: c for c in EU27 for name in c.themis_ro}
