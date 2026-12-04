- `get_exports` answers a market year that ESR holds no data for, such as 1900, with the empty
  list and a note in `meta.notes` naming ESR's answer, HTTP 404 with an empty body, where it
  raised `NoDataForYear`, so a caller that caught that error reads the note instead. A market
  year without exports still answers the empty list without a note.
  (https://github.com/xippios/sdk-usda-esr/issues/88)
