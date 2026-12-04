- The descriptions of the MCP tools `usda_esr_list_commodities`, `usda_esr_list_countries`,
  `usda_esr_list_regions` and `usda_esr_list_units_of_measure`, and the README's example of
  `list_countries`, no longer state the day the package fetched the list, which the next
  refresh of the lists would leave false. Each answer's `meta.retrieved_at` holds the time of
  the fetch. (https://github.com/xippios/sdk-usda-esr/issues/81)
