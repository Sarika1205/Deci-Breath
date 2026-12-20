# 0007. Rename the product from Anila to Deci-Breath

Date: 2026-12-21. Status: accepted. Supersedes the name chosen in [ADR 0001](0001-umbrella-brand-anila.md).

## Context

"Anila" (Sanskrit for air) named only half of the product, which covers air and noise. The owner
wanted one invented name that carries both and is not already used by a brand or website.

## Decision

- The product is **Deci-Breath**: decibel + breath, the noise you hear and the air you breathe.
- The GitHub repository is renamed to `Deci-Breath`. The Python package (`maunam`), CLI, API paths
  and environment variables keep their names, as ADR 0001 decided, so nothing that deploys or
  calls the API has to change. **Maunam** stays the name of the noise layer.
- Browser storage keys keep their old `anila.` prefix so people keep their language and
  low-bandwidth settings.

## Checks done and not done

- On 2026-12-21, `deci-breath.com` and `decibreath.com` were unregistered (Verisign RDAP returned 404) and a web search
  for the exact word found no brand or site. The closest name found was "DeBreath", an audio
  plugin by Waves.
- Not yet done: an IP India trademark search (<https://tmrsearch.ipindia.gov.in/>), and a check
  of whether the `.in` domain is free. Both are needed before a formal launch.
