I'll research Sweden's statistical sources systematically. Let me start by enumerating IMF/IFS series for quarterly GDP and monthly CPI.

I found candidates. I can see:
- Quarterly nominal GDP: `Q.SE.NGDP_SA_XDC` (seasonally adjusted) and `Q.SE.NGDP_NSA_XDC` (not seasonally adjusted)
- Monthly CPI: `M.SE.PCPI_IX` (all items index)

Let me probe these candidates, and also check for wage series:

Excellent findings:
- Both quarterly GDP series work. I'll use the SA (seasonally adjusted) version.
- CPI index works perfectly (monthly, index ~139).
- Found a wage series: `M.SE.LWR_IX` - but it's an **index**, not a nominal wage level.

Let me probe the wage index to confirm it's just an index (which wouldn't be usable as a nominal wage), and also check the World Bank sources for population and annual GDP:

All World Bank series confirmed. Now let me analyze the wage situation:
- The IMF/IFS wage series `M.SE.LWR_IX` is an **index** (value ~121) and ends in 2017-04 - it's both the wrong format (index, not nominal) and severely outdated.

Let me check if there are other wage-related series in other datasets, perhaps from Eurostat (Sweden being an EU member):

Eurostat datasets are not accessible. Let me check OECD instead:

OECD also not accessible. Let me try to search more broadly within IMF/IFS for any other labor-related series:

No additional nominal wage series available. The IMF/IFS only has:
- `LWR_IX` - Wage Rates Index (ends 2017, and is an index, not a nominal level)
- Unit Labor Cost indices (not suitable - these are indices, not wages)

Since I cannot find a suitable **monthly nominal wage in local currency (SEK)** - only an outdated index - I should set `wage_monthly` to null.

Let me verify my unit calculations are correct:
- **Quarterly GDP**: ~1.6 million SEK per quarter → that's about 6.4 trillion SEK annually. World Bank confirms annual GDP is ~6.4 trillion SEK. So quarterly is in **millions**.
- **Annual GDP**: ~6.5 trillion SEK - this is in plain LCU (not millions).
- **Population**: ~10.5 million persons.
- **CPI**: ~139 - this is an index.

Now I have all verified data. Let me emit the configuration: