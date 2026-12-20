"""The registry of every external dataset Deci-Breath touches, with its licence and verified status.

Status values are set from real reachability checks (see docs/data-sources.md for the log).
A source marked "unavailable" is never silently replaced with made-up data.
"""

from dataclasses import dataclass

from decibreath.models import Provenance


@dataclass(frozen=True)
class Source:
    id: str
    name: str
    publisher: str
    url: str
    licence: str
    licence_url: str
    provenance: Provenance
    status: str
    notes: str


GODL = (
    "Government Open Data License – India",
    "https://data.gov.in/government-open-data-license-india",
)
ODBL = ("ODbL 1.0", "https://opendatacommons.org/licenses/odbl/1-0/")

SOURCES: tuple[Source, ...] = (
    Source(
        id="cpcb-nanmn-2019-2020",
        name="Zone-wise Ambient Noise Level Data of Seven Cities during 2019 and 2020",
        publisher="CPCB / MoEFCC, via Rajya Sabha answer, published on data.gov.in",
        url="https://api.data.gov.in/resource/6f0c1237-5e31-4545-8909-78504949da97",
        licence=GODL[0],
        licence_url=GODL[1],
        provenance=Provenance.official,
        status="verified",
        notes="70 NANMN stations in 7 cities. Annual day/night Leq for 2019 and 2020 and the "
        "prescribed limit per station. Station coordinates are not published; we geocode the "
        "station name (marked approximate).",
    ),
    Source(
        id="cpcb-nanmn-2015",
        name="Ambient noise level data of seven cities in 2015",
        publisher="CPCB / MoEFCC, via data.gov.in",
        url="https://api.data.gov.in/resource/bbf2cfaf-d4d6-4ee4-86f1-d64b78964448",
        licence=GODL[0],
        licence_url=GODL[1],
        provenance=Provenance.official,
        status="verified",
        notes="Used for the multi-year trend only.",
    ),
    Source(
        id="cpcb-nanmn-2011-2014",
        name="Status of noise levels of 07 metropolitan cities during 2011-2014",
        publisher="CPCB / MoEFCC, via data.gov.in",
        url="https://api.data.gov.in/resource/f9842649-5023-4423-88f2-5ec22162e112",
        licence=GODL[0],
        licence_url=GODL[1],
        provenance=Provenance.official,
        status="verified",
        notes="City-level aggregates; used for the long-run trend chart only.",
    ),
    Source(
        id="kspcb-stations-2019-2021",
        name="KSPCB monthly station noise levels (Bengaluru, 20 resources)",
        publisher="Karnataka State Pollution Control Board, via data.gov.in",
        url="https://www.data.gov.in/search?title=Noise%20Levels%20Measured",
        licence=GODL[0],
        licence_url=GODL[1],
        provenance=Provenance.official,
        status="unavailable",
        notes="Listed in the catalogue but not API-enabled (total=0) and file downloads return "
        "HTTP 403. Not used.",
    ),
    Source(
        id="noisecapture-india",
        name="NoiseCapture community measurements — India export",
        publisher="Université Gustave Eiffel / CNRS (Noise-Planet)",
        url="https://data.noise-planet.org/dump/India.zip",
        licence=ODBL[0],
        licence_url=ODBL[1],
        provenance=Provenance.crowd,
        status="verified",
        notes="1-second LAeq samples from Android phones with GPS. Phone microphones are "
        "uncalibrated: treat levels as indicative (±5 dB or worse). Cite Bocher et al. 2017, "
        "Data in Brief 14, 498–503.",
    ),
    Source(
        id="osm-overpass",
        name="OpenStreetMap — schools, hospitals, courts, markets, roads, land use",
        publisher="OpenStreetMap contributors, via Overpass API",
        url="https://www.openstreetmap.org/copyright",
        licence=ODBL[0],
        licence_url=ODBL[1],
        provenance=Provenance.official,
        status="verified",
        notes="Queried through the maps.mail.ru Overpass mirror (overpass-api.de timed out "
        "during verification).",
    ),
    Source(
        id="nyc-311-noise",
        name="NYC 311 Service Requests — noise complaint types",
        publisher="City of New York, NYC Open Data",
        url="https://data.cityofnewyork.us/resource/erm2-nwe9",
        licence="NYC Open Data Terms of Use",
        licence_url="https://opendata.cityofnewyork.us/overview/#termsofuse",
        provenance=Provenance.official,
        status="validation-only",
        notes="Used only to validate complaint de-duplication and case clustering. Never shown "
        "on the India map.",
    ),
    Source(
        id="barcelona-xarxasoroll",
        name="Barcelona environmental noise monitoring network (1-minute LAeq)",
        publisher="Ajuntament de Barcelona, Open Data BCN",
        url="https://opendata-ajuntament.barcelona.cat/data/en/dataset/xarxasoroll-equipsmonitor-dades",
        licence="CC BY 4.0",
        licence_url="https://creativecommons.org/licenses/by/4.0/",
        provenance=Provenance.official,
        status="unavailable",
        notes="Station list reachable via the CKAN datastore, but every readings ZIP returned "
        "HTTP 403 during verification. Not used.",
    ),
    Source(
        id="sonyc",
        name="SONYC Urban Sound Tagging",
        publisher="NYU / SONYC, via Zenodo",
        url="https://zenodo.org/records/3966543",
        licence="CC BY 4.0",
        licence_url="https://creativecommons.org/licenses/by/4.0/",
        provenance=Provenance.official,
        status="unavailable",
        notes="Reachable, but contains audio clips and sound-class labels only — no calibrated "
        "SPL time series — so it cannot validate a dB surface. Not used.",
    ),
    Source(
        id="decibreath-contributions",
        name="Deci-Breath phone-microphone contributions",
        publisher="Deci-Breath contributors",
        url="/api/v1/contributions",
        licence=ODBL[0],
        licence_url=ODBL[1],
        provenance=Provenance.crowd,
        status="verified",
        notes="Uncalibrated phone microphones, A-weighted in the browser. Locations are snapped "
        "to a 100 m grid before storage; published only as aggregates.",
    ),
)

SOURCES_BY_ID = {s.id: s for s in SOURCES}
