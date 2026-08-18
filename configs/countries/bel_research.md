I'll research Belgium's statistical sources systematically. Let me start by enumerating IMF/IFS series for quarterly GDP and monthly CPI.

I found candidates for both quarterly GDP and monthly CPI. Let me probe the nominal GDP series (both SA and NSA) and the CPI index:

Excellent! Both quarterly GDP series are working. The SA version shows ~156,000 million EUR for Q1 2025, which matches Belgium's GDP scale (~600 billion EUR annually / 4 quarters ≈ 150 billion per quarter = 150,000 million). The CPI is an index at ~145.

Now let me probe the World Bank series for annual GDP and population:

Both World Bank series are working:
- Annual GDP: ~642 billion EUR (642,015,300,000) - in plain LCU
- Population: ~11.9 million persons

Now let me search for monthly wage series in IMF/IFS:

No wage series in IMF/IFS for Belgium. Let me check Eurostat, which often has European wage data. First let me list datasets to find relevant ones:

Let me try OECD for wage data:

Let me also check if IMF IFS has any labour-related series at monthly frequency:

These are unemployment rates and unit labor cost indices - not actual wage levels. Let me also check quarterly frequency for wages in case there's something there:

There's a quarterly wage rates index. However, this is an index, not a nominal wage level in local currency. Per the instructions, "An index (unit 'index') is NOT a wage level in local currency." But let me probe it to confirm:

The quarterly wage index has no data anyway. Since IMF/IFS has no suitable monthly nominal wage series for Belgium, and I cannot access Eurostat or OECD through these APIs, I'll set wage_monthly to null.

Let me verify I have all the required series by summarizing what I found:

1. **Quarterly Nominal GDP (SA)**: `IMF/IFS/Q.BE.NGDP_SA_XDC` - ~156,000 million EUR per quarter, in millions LCU ✓
2. **Annual Nominal GDP**: `NY.GDP.MKTP.CN` - ~642 billion EUR, in plain LCU ✓
3. **Population**: `SP.POP.TOTL` - ~11.9 million persons ✓
4. **Monthly CPI**: `IMF/IFS/M.BE.PCPI_IX` - Index ~145 ✓
5. **Monthly Wage**: None found - will be null

Now I'll emit the configuration: