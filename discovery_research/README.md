# Zen Quant discovery research — isolated intake

This module is offline, uses only the Python standard library, and never invokes
the production scanner, paper bot, notifications, or a broker. It compares a
timestamped discovery list with the scanner's static DEFAULT_UNIVERSE (parsed
without executing the scanner). It only admits new names with matching active,
tradable US-listed asset records and a provider has_options flag. ETFs and
leveraged products may be present; instrument-type and contract liquidity checks
must occur later. Do not treat the result as a trade or option recommendation.

## Data paths

- Free Finviz: manually enter ticker symbols from the ordinary site's screener
  with the observation timestamp. No scraping, credentials, bypasses or paid
  service is required. Example research filters: relative volume, unusual
  volume, price momentum and sector; record exact filters for every snapshot.
- Authorized Finviz export: if the user has export/API access and applicable
  permissions, use the same schema. No automatic API access is implemented.
- Alpaca most-active-by-volume list: a separate comparator from the authorized
  market data tool. Raw share volume is not relative volume or a momentum signal.

No data is fetched by this module. Keep snapshots private; do not commit vendor
data, credentials, or personal information to a public repository.

Example input (synthetic, not real market data):
```json
{
  "snapshot": {"source":"finviz_manual","observed_at":"2027-01-04T20:30:00Z","symbols":["ABC"]},
  "assets": {"ABC":{"symbol":"ABC","class":"us_equity","exchange":"NYSE","status":"active","tradable":true,"attributes":["has_options"]}}
}
```

```sh
python -m unittest discover -s discovery_research -v
python discovery_research/discovery.py --baseline zen_scanner.py --snapshot private_input.json --as-of 2027-01-04T20:30:00Z --output private_report.json
```

## Five-session shadow trial

On each of five actual exchange sessions, capture both sources (Finviz only if
available through authorized access), exact cutoff and settings, provider
timestamps, asset observations, all exclusions and missing data. A snapshot
older than 24 hours or later than the supplied evaluation cutoff fails intake;
the operator must independently check exchange session and source/asset
freshness at that cutoff. Preserve the original production universe and use
the same separately vetted chart-first evaluator on both baseline and newly
discovered names, with the same completed-bar provider, price-space and
structural >=2R gates. Report counts for input coverage, overlap, incremental
eligible candidates, chart qualification and rejection reasons. Track all
matured observations (including failures), with one/three/five-session
follow-up if available, as underlying diagnostic outcomes, not option returns.
Do not splice provider prices. No rank promotion, orders, changes to workflows,
scheduled tasks, or production rules. Five sessions are an operational
feasibility trial, not proof of an edge; follow-up is needed before any decision.

This first intake has no chart evaluator or outcome engine integration; those
are explicit next steps after actual Finviz observations are available.
