"""Air quality for all of India (the "Deci-Breath" layer).

Two sources, never mixed:

* modelled: CAMS global forecasts via the Open-Meteo Air Quality API, sampled on a ~0.5° grid
  plus major city centres. Keyless. About 45 km resolution: not a measurement.
* measured: CPCB CAAQMS stations via data.gov.in, only when ``DATAGOV_API_KEY`` is set.

The Indian National AQI (NAQI) is computed here from modelled concentrations (see ``naqi``).
"""
