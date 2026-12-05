- Where the call reads the release list, `get_exports` for a commodity's current market year
  and `get_weekly_series` for a range ending in it set `meta.vintage` to the commodity's release
  time as ESR's release list prints it, `"2026-10-22T08:30:42.67"`, and `meta.published_at` to
  that time without a zone, with `meta.published_at_naive` set, where both stayed empty, and
  `meta.retrieved_at` to the oldest of the list's time and the rows'. They read the list
  already for the refusal of an unreleased year, a market year from the calendar year on, so no
  call sends a request more; every other market year leaves both empty, as does a
  calendar-year commodity's current market year in January until ESR releases a week of the new
  year, and the tools' descriptions say why: the rows state no release, and the list's time,
  the commodity's last release, may be another market year's. The list and the exports are two
  reads, each cached for 300 s, so an answer read across a release can name the release before
  or after the one its rows come from. (https://github.com/xippios/sdk-usda-esr/issues/70,
  https://github.com/xippios/sdk-usda-esr/issues/107,
  https://github.com/xippios/sdk-usda-esr/issues/108)
