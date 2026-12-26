# Huerto Lican Ray

Dashboard: https://fernando951.github.io/lican-ray/

- `index.html` — the dashboard. Reads state.json live from a secret Gist on every load. Logic in JS.
  With `?vista=quincena` it shows only the current half month and older tasks not logged; the email links there.
- `build_digest.py` — computes `digest.json` and `alerts.json` (separate Python copy of the same logic;
  change both together).
- `digest.json` / `alerts.json` — read by the scheduled tasks. The email goes out on the 1st and
  the 16th of each month; `digest.json` holds its text under `half_months`.
