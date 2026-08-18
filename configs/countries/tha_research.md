I'll research the statistical sources for Thailand systematically. Let me start by enumerating IMF/IFS series for quarterly GDP and monthly CPI.

I found quarterly GDP series and monthly CPI options. I can see:
- `Q.TH.NGDP_SA_XDC` - Nominal GDP, Seasonally Adjusted (preferred)
- `Q.TH.NGDP_NSA_XDC` - Nominal GDP, Not Seasonally Adjusted
- `M.TH.PCPI_IX` - Consumer Price Index

Let me probe these candidates, and also check World Bank for annual GDP and population:

All core series are confirmed. Let me analyze the units:
- Quarterly GDP: ~4.7 million THB per quarter → clearly in millions (annual ~18 trillion THB matches World Bank)
- Annual GDP: ~18.97 trillion THB → in plain LCU
- Population: ~71.6 million → in persons
- CPI: ~122 → index

Now let me search for wage series in IMF/IFS:

No wage or earnings series found in IMF/IFS for Thailand. Let me also check quarterly frequency and try other search terms:

The labor market series in IMF/IFS are employment/unemployment indices and rates, not wage levels. Let me check if OECD has wage data for Thailand:

OECD provider seems unavailable. Let me try ILO (International Labour Organization) which commonly has wage data:

Let me try searching for any wage data in Thailand via other approaches. Let me check what datasets IMF has:

Let me try without filter:

The dataset listing seems to be having issues. Let me do one final check with a broader search in IFS for any salary/compensation related series:

Those are government fiscal compensation of employees (aggregate), not individual wage series. These are not suitable.

I have verified all the core series. The wage_monthly will be null since no official monthly nominal wage series in local currency exists in IMF/IFS for Thailand.

Let me now emit the configuration: