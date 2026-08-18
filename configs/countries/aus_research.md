I'll research Australian statistical sources systematically. Let me start by enumerating IMF/IFS for quarterly and monthly series.

Good, I found quarterly nominal GDP options. The monthly CPI search returned nothing - let me search quarterly for CPI and also try other filters for monthly.

Australia doesn't publish a monthly CPI in IMF/IFS - they have quarterly CPI only. This is a known issue with Australia (they historically only published quarterly CPI). Let me check if there's now a monthly CPI available through other sources. Let me also probe the quarterly GDP and quarterly CPI series, and search for wages.

Good data for quarterly GDP (both SA and NSA) and quarterly CPI. Now I need to check for a monthly CPI. Australia started publishing a monthly CPI indicator in 2022. Let me check OECD and also look for quarterly wages.

Let me check the wage rate index and also look for a monthly CPI through other datasets.

The wage rate series (LWR_IX) is an index (not a nominal wage level in AUD) and only goes to 2022Q1, so it won't work. The World Bank annual GDP and population data look good.

Australia is a special case - they only publish CPI quarterly through the ABS (Australian Bureau of Statistics). However, since 2022 the ABS has also started publishing a monthly CPI indicator. Let me search more for monthly CPI data.

No monthly CPI in Australia's IMF/IFS data - this is expected as Australia historically only published quarterly CPI. Let me search for wage data in quarterly frequency and check for any potential monthly CPI via another approach.

The only wage data in IMF/IFS is the Wage Rates Index (LWR_IX), which is an index (not a nominal wage in AUD) and ends in 2022. This doesn't meet our requirements for a monthly nominal wage in local currency.

Let me check if there's any possibility of getting monthly CPI data from other providers. But given Australia's statistical infrastructure, I need to acknowledge that:
1. Australia only publishes quarterly CPI officially (the ABS monthly CPI indicator started in 2022)
2. IMF/IFS doesn't have monthly CPI for Australia

Let me verify that quarterly CPI will need to be the solution and finalize the configuration.

Let me also verify the World Bank data once more and confirm all details:

This World Bank CPI is annual, not monthly. Australia is a unique case where monthly CPI is not readily available through standard international statistical sources. The ABS only started publishing a monthly CPI indicator in 2022 and it may not be in IMF/IFS yet.

Given the requirements state "Monthly is required", but Australia simply doesn't publish monthly CPI through IMF/IFS, this is a significant constraint. Let me document this clearly and use the quarterly CPI as the best available option, noting this as an open question.

Now let me finalize the configuration with what I've successfully verified:

**Summary of verified data:**
1. **Quarterly Nominal GDP (SA)**: IMF/IFS/Q.AU.NGDP_SA_XDC - values ~700,000 (millions AUD), verified ✓
2. **Annual Nominal GDP**: World Bank NY.GDP.MKTP.CN - ~2.78 trillion AUD, verified ✓  
3. **Population**: World Bank SP.POP.TOTL - ~27 million, verified ✓
4. **CPI**: IMF/IFS/Q.AU.PCPI_IX - quarterly only (index ~147), verified ✓
5. **Wage**: LWR_IX is an index ending 2022 - not suitable; no monthly nominal wage available