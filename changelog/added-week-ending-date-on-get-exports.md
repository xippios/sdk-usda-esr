- `get_exports` takes `week_ending_date`, named after ESR's `weekEndingDate`, which keeps the
  rows of one week after the one request: `get_exports(1201, 2024,
  week_ending_date=date(2024, 8, 1))` is the 11 destinations of cottonseed's week ending
  2024-08-01. A date whole weeks after the newest week of the commodity's current market year,
  where the call reads the release list, up to the week that holds the market year's last day,
  raises `NotFoundError` naming that newest week, as a week ESR has not released. Any other
  date that ends no week of an answer with rows, one on another weekday or past that last week
  among them, raises `InvalidRequestError` naming the two nearest week ending dates, and the
  MCP tool's cap note names the argument. (https://github.com/xippios/sdk-usda-esr/issues/36,
  https://github.com/xippios/sdk-usda-esr/issues/109,
  https://github.com/xippios/sdk-usda-esr/issues/113)
