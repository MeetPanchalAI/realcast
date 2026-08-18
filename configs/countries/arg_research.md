I'll research Argentina's statistical sources systematically. Let me start by enumerating IMF/IFS series for quarterly GDP and monthly CPI.

I found candidates for both quarterly GDP and monthly CPI. Let me probe the nominal GDP series (both SA and NSA) and the CPI:

Good, I have quarterly nominal GDP data. The SA version looks good with values around 198 million (in millions of ARS). However, the monthly CPI has no observations. Let me search for alternative CPI series and also check World Bank for annual GDP and population:

World Bank annual GDP and population are working. The IMF CPI for Argentina has no data. Let me look for CPI in other datasets or providers. Let me check if there's CPI data elsewhere:

The only CPI series in IMF/IFS has no data. Let me check OECD for Argentina's CPI:

Let me try Eurostat and other providers for CPI data:

Let me try the World Bank for CPI:

Let me look for Argentina's CPI in other IMF datasets:

Let me try probing the CPI series directly with a different format:

There's an IMF/CPI dataset with Argentine CPI. Let me probe the all-items CPI index:

Excellent! The CPI series from IMF/CPI works. Now let me search for wage series:

I found wage rate series - but they are indices, not nominal wages in local currency. Let me probe them to confirm:

This is an index and the data ends in 2015 - not useful. Let me search for labor income or compensation series:

Let me check quarterly series more broadly for compensation/income:

Let me check if there are ILO (International Labour Organization) datasets with Argentine wage data:

Let me also look for INDEC (Argentina's statistics office) in DBnomics:

Let me try broader ILO search:

Based on my research, I have not found a suitable monthly nominal wage series for Argentina in the available databases. The wage series I found (LWR_IX) is an index and ended in 2015. The instructions are clear that an index is not acceptable as a wage level, and null is the correct answer when no suitable wage series exists.

Let me verify the World Bank annual GDP unit - the value 847,622,872,687,300 for 2025 looks like it's in plain LCU (around 847 trillion ARS which makes sense for Argentina with high inflation):

Now let me emit the config with what I've verified: