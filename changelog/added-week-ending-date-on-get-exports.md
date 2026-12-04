- `get_exports` takes `week_ending_date`, named after ESR's `weekEndingDate`, which keeps the
  rows of one week after the one request: `get_exports(1201, 2024,
  week_ending_date=date(2024, 8, 1))` is the 11 destinations of cottonseed's week ending
  2024-08-01. A date that ends no week of an answer with rows raises `InvalidRequestError`
  naming the two nearest week ending dates, and the MCP tool's cap note names the argument.
  (https://github.com/xippios/sdk-usda-esr/issues/36)
