I'll research statistical sources for Austria. Let me start by enumerating IMF/IFS series for quarterly GDP and monthly CPI.

I found the key series. Let me probe the nominal GDP (both SA and NSA) and the CPI index series:

All three series look good. The quarterly nominal GDP SA is in millions of EUR (quarterly values around 120,000 million = 120 billion EUR, which matches Austria's economy). The SA version has data through 2025Q2 which is more recent than NSA. The CPI is an index.

Now let me check the World Bank series for annual GDP and population:

The annual GDP from World Bank is good - around 477-512 billion EUR annually (values in LCU, i.e., plain EUR). Let me retry the population series with a different approach:

Population data is good - around 9.2 million persons, which is correct for Austria.

Now let me search for monthly wage series in IMF/IFS:

I found wage series but they appear to be indexes. Let me probe the LWR_IX to confirm:

This is a wage index (values around 132), not a nominal wage level in EUR. Also it ends in May 2022 which is quite stale. The pipeline needs nominal wage levels in local currency, not an index.

Let me check if Eurostat might have better wage data for Austria:

Let me try with the correct capitalization:

Let me search for labour-related series in IMF IFS more broadly:

The only wage series available is LWR_IX which is an index. Let me also check OECD datasets for wages:

Let me try without the filter:

Let me check quarterly wage series at IMF:

Only index-type wage series are available. The required wage_monthly needs to be nominal wages in local currency (not an index). Since IMF/IFS only has wage rate indexes for Austria, and I cannot access other providers to find nominal wage levels in EUR, I should set wage_monthly to null.

Let me do a final verification of the units:
- Quarterly GDP: ~122,000 million EUR per quarter → ~488 billion EUR annually. World Bank shows ~494 billion EUR for 2024 - this is consistent. The IMF series is in millions.
- Annual GDP World Bank: ~494 billion EUR (values shown as ~494,087,556,000 which is plain EUR, i.e., LCU)
- Population: ~9.2 million persons
- CPI: Index around 152-154

Now I have all the verified series. Let me emit the configuration: