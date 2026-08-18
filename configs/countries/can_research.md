I'll research the statistical sources for Canada systematically. Let me start by enumerating IMF/IFS series for quarterly GDP and monthly CPI.

I found the candidates. Let me probe the nominal GDP series (both SA and NSA) and the CPI index:

All three series probed successfully. The quarterly GDP values (~757,000-800,000) are in millions of CAD, which aligns with Canada's annual GDP of ~3 trillion CAD. The SA series is preferred. Now let me probe the World Bank series for annual GDP and population:

Both World Bank series verified. Annual GDP is ~3.2 trillion CAD (in plain LCU), population is ~41.6 million persons. Now let me search for a wage series in IMF/IFS:

No wage/earnings series in IMF/IFS for Canada. Let me also check for labour-related series more broadly:

The labour series found are employment indices, labor force numbers, and unemployment rates - not wage levels. Let me also check OECD which might have Canadian wage data:

OECD provider is not available. Let me check Eurostat which sometimes covers OECD countries:

Eurostat also not available via this route. Let me try quarterly frequency for wages:

No wage or earnings series in IMF/IFS at any frequency for Canada. Statistics Canada publishes wage data (SEPH - Survey of Employment, Payrolls and Hours) but that's not available through these APIs. I should set wage_monthly to null.

Let me now emit the configuration with all verified series: