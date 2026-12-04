- `get_exports` for a commodity's current market year, and `get_weekly_series` for a range
  ending in it, set `meta.vintage` to the commodity's release time as ESR's release list prints
  it, `"2026-10-22T08:30:42.67"`, and `meta.published_at` to that time without a zone, with
  `meta.published_at_naive` set, where both stayed empty. They read the release list that they
  read already for the refusal of an unreleased year, so no call sends a request more, and every
  other market year leaves both empty. (https://github.com/xippios/sdk-usda-esr/issues/70)
