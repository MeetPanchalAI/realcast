I'll research Israel's statistical sources systematically. Let me start by enumerating IMF/IFS series for quarterly GDP and monthly CPI.

I found the key series. Now let me probe the nominal GDP series (both SA and NSA) and the CPI index:

Excellent! The quarterly GDP series look good. The SA version has ~513,755 million ILS which annualizes to about 2 trillion ILS - that's the right magnitude for Israel's GDP. The CPI is an index around 126. Now let me check World Bank for annual GDP and population:

World Bank shows annual GDP ~2.1 trillion ILS (plain LCU, not millions) and population ~10 million. Now let me search for wage series in IMF/IFS:

There's a wage rates index. Let me probe it, but I notice it's an index, not a nominal level in local currency:

This is a wage index (value around 128) and it ends in 2021 - it's stale and not a nominal wage level. Let me check if there are any other labor-related series that might be nominal wages:

No nominal wage level in LCU - only indexes. Let me also check OECD as they sometimes have wage data for Israel:

The OECD provider is unavailable. Let me check if there are quarterly wage series in IMF/IFS:

Still only indexes. Let me also look at other potential wage-related keywords:

No nominal wage level series available. The only wage series in IMF/IFS is an index (LWR_IX) which ended in 2021 and is not a nominal level in local currency. I should set wage_monthly to null.

Let me verify my findings are consistent. The World Bank annual GDP (~2.1 trillion ILS) and the quarterly IMF GDP (~500k million ILS per quarter = ~2 trillion annualized) align correctly.

Now I have all the information I need to emit the configuration: