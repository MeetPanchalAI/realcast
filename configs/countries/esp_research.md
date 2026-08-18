I'll research statistical sources for Spain systematically. Let me start by enumerating IMF/IFS series for quarterly GDP and monthly CPI.

I found the key series. For quarterly GDP, I see both seasonally adjusted (NGDP_SA_XDC) and non-seasonally adjusted (NGDP_NSA_XDC) nominal versions. For CPI, I have PCPI_IX. Let me probe these candidates:

Excellent! All three series probe successfully:
- Quarterly nominal GDP (SA): ~416,561 million EUR per quarter (Spain's annual GDP is ~1.5 trillion EUR, so ~400k million per quarter is correct)
- Quarterly nominal GDP (NSA): Also available
- Monthly CPI: Index around 135, good coverage to 2025-07

Now let me probe the World Bank series for annual GDP and population:

Both World Bank series work:
- Annual nominal GDP: ~1.69 trillion EUR (in plain LCU, not millions)
- Population: ~49 million persons

Now let me search for wage series in IMF/IFS:

I found a wage series: LWR_IX (Wage Rates Index). But this is an INDEX, not a nominal wage level in local currency. Let me probe it to confirm, and also check Eurostat which is the primary source for EU countries:

The IMF wage index is stale (ends Dec 2000), and it's an index anyway, not a nominal wage level in LCU. Let me try listing Eurostat datasets differently:

Eurostat provider seems unavailable. Let me try searching IMF IFS for labour cost or any other wage-related series at quarterly frequency:

All wage series in IMF/IFS are either:
- Index series (LWR_IX) - not a nominal wage level
- Percentage changes - not levels
- Unit labor cost indices - not wages

Let me probe the quarterly wage index to check its coverage, and also look at OECD for wage data:

The quarterly wage index ends in 2018Q2 and is an index (not nominal level in LCU). Let me try OECD enumerate directly for Spain at monthly frequency with "EARN":

Let me check what OECD datasets might exist and also try INE (Spain's national statistics office) via DBnomics:

Let me try searching OECD with a different dataset:

Based on my research, there is no suitable monthly nominal wage series in LCU available for Spain in the IMF/IFS database. The only wage-related series are:
1. Index series (not nominal levels in LCU) - not acceptable
2. Percentage change series - not levels
3. The quarterly wage index ends in 2018, so is stale

The Eurostat and OECD providers are not responding. Given the constraints, I should set wage_monthly to null, which is the correct answer when no suitable series exists.

Now I have all the verified series. Let me emit the configuration: