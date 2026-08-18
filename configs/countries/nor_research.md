I'll research Norway's statistical sources systematically. Let me start by enumerating IMF/IFS series for quarterly GDP and monthly CPI.

I found the key series. I see:
- Quarterly nominal GDP: `Q.NO.NGDP_SA_XDC` (seasonally adjusted) and `Q.NO.NGDP_NSA_XDC` (unadjusted)
- Monthly CPI: `M.NO.PCPI_IX` (all items index)

Let me probe these candidates, and also check World Bank for annual GDP and population:

Excellent! All core series are verified. Let me analyze the units:
- Quarterly GDP: ~1.37 million NOK per quarter = ~5.5 trillion NOK annually, which matches World Bank's ~5.5 trillion. So quarterly GDP is in **millions of NOK**.
- World Bank annual GDP: ~5.5 trillion NOK (plain LCU)
- Population: ~5.6 million persons
- CPI: Index ~150 (index)

Now let me search for wage series in IMF/IFS:

No monthly wage or earnings series in IMF/IFS for Norway. Let me also check quarterly:

I found a quarterly wage index `Q.NO.LWR_IX`. However, this is an **index**, not a wage level in local currency. Let me probe it to confirm:

This wage index ends in 2017Q1 and is an **index** (not a wage level in local currency). Per the rules, an index is NOT a wage level in local currency, so this cannot be used for `wage_monthly`.

Let me check if OECD or Eurostat has Norwegian wage data since Norway participates in some Eurostat statistics:

OECD is not available. Let me check Eurostat for wage data:

Eurostat is also not available via this API. Let me try searching for other potential wage series in IMF/IFS with different terms:

The compensation series is for government fiscal expense, not an average wage series. 

Based on my research:
- IMF/IFS has only a quarterly wage index (LWR_IX) which ended in 2017 and is an index, not a wage level
- No monthly wage series exists in IMF/IFS for Norway
- Eurostat and OECD APIs are unavailable

I will set `wage_monthly` to null as no suitable monthly nominal wage series in local currency exists in the available data sources.

Now let me emit the configuration: