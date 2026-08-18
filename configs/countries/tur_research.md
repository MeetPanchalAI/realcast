I'll research Turkey's statistical sources systematically. Let me start by enumerating IMF/IFS for quarterly and monthly series.

I found the relevant series. Now let me probe the nominal GDP (both SA and NSA) and the CPI:

Excellent! Both quarterly GDP series and the CPI are available. The SA version has better data for nowcasting. The values (~12-13 million) are in millions of TRY, which is correct for Turkey's GDP. Now let me check World Bank for annual GDP and population:

World Bank data is available. The annual GDP is ~63 trillion TRY (in plain LCU), while quarterly GDP is ~12-13 million (in millions). These are consistent. Now let me search for monthly wage series:

No wage series in IMF/IFS for Turkey. Let me check OECD as Turkey is an OECD member:

Let me try looking for labor-related series in IMF/IFS more broadly:

No wage series available for Turkey in IMF/IFS at any frequency. Let me try Eurostat as Turkey has some coverage there:

The Eurostat and OECD providers appear to be unavailable. Let me check the quarterly IFS for labor cost indices:

No wage or labor cost series for Turkey in the available datasets. Based on my research, Turkey does not have an official monthly nominal wage series available through IMF/IFS or the accessible international databases. I will set wage_monthly to null.

Now let me emit the configuration with all verified series: