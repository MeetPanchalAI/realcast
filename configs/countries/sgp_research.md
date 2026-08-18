I'll research Singapore's statistical sources systematically. Let me start by enumerating IMF/IFS series for quarterly GDP and monthly CPI.

I found the nominal GDP (Q.SG.NGDP_NSA_XDC) and CPI index (M.SG.PCPI_IX). Note that only NSA (not seasonally adjusted) nominal GDP exists - there's no SA version. Let me also search for wages and probe the candidates:

Both GDP and CPI series look good. The quarterly GDP values around 183K-188K million SGD (i.e. ~183-188 billion SGD quarterly) are reasonable for Singapore. The CPI is an index around 134. No wage/earnings series in IMF/IFS for Singapore.

Let me check World Bank for population and annual GDP, and also search for wage series in OECD:

World Bank data looks good - annual GDP around 789 billion SGD (in plain LCU), population around 6.1 million. OECD provider isn't available. Let me search for wage series in other potential sources:

No wage series found in IMF/IFS for Singapore. Let me check if there are any other potential wage-related datasets:

Dataset listings aren't working. Let me try ILO for wage data:

Let me try a broader search within IMF/IFS to see what else is available for Singapore:

Those are Unit Labor Cost indices, which are NOT wages - they combine wages with productivity and are unsuitable. Let me verify if there are any other series that might be wages:

No wage series found. Singapore's Department of Statistics publishes wage data but it's not available through IMF/IFS or accessible APIs I can verify. I have all the required series verified. Let me emit the configuration: