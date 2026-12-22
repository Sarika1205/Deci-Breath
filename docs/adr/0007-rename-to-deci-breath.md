# 0007. Rename the product from Anila to Deci-Breath

Date: 2026-12-21. Status: accepted. Supersedes the name chosen in [ADR 0001](0001-umbrella-brand-anila.md).

## Context

"Anila" (Sanskrit for air) named only half of the product, which covers air and noise. The owner
wanted one invented name that carries both and is not already used by a brand or website.

## Decision

- The product is **Deci-Breath**: decibel + breath, the noise you hear and the air you breathe.
- The GitHub repository is renamed to `Deci-Breath`. At the owner's request the code follows: the
  Python package and CLI are `decibreath`, environment variables start with `DECIBREATH_`, and
  the separate "Maunam" noise-layer name is dropped. API paths do not change.
- The backend moved to a new Render web service, `deci-breath` (`deci-breath.onrender.com`), that
  uses the same database and login secret, so accounts and recordings carry over. The old
  `maunam` service is suspended as a fallback.
- Kept on purpose: the database name (`maunam-db`) and the original `render.yaml` Blueprint
  names, so a Blueprint sync never creates a second database; and the sign-in cookie names, so
  nobody is signed out.
- Browser storage keys keep their old `anila.` prefix so people keep their language and
  low-bandwidth settings.

## Checks done and not done

- On 2026-12-21, `deci-breath.com` and `decibreath.com` were unregistered (Verisign RDAP returned 404) and a web search
  for the exact word found no brand or site. The closest name found was "DeBreath", an audio
  plugin by Waves.
- Not yet done: an IP India trademark search (<https://tmrsearch.ipindia.gov.in/>), and a check
  of whether the `.in` domain is free. Both are needed before a formal launch.

## Update 2026-12-22

The sign-in cookies are now `decibreath_at`, `decibreath_rt` and `decibreath_csrf` (everyone is
signed out once), and `render.yaml` uses the Blueprint names `deci-breath` / `deci-breath-db`:
the live service and database are no longer Blueprint-managed.
