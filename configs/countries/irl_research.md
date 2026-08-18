I'll research Ireland's statistical sources systematically. Let me start by enumerating IMF/IFS series for quarterly GDP and monthly CPI.

I found good candidates. Let me probe the nominal GDP series (both SA and NSA) and the CPI index:

Excellent! All three series probe successfully. The quarterly GDP values (~150,000 million EUR per quarter = ~600 billion EUR annually) are reasonable for Ireland in millions of LCU. The CPI is an index around 130. Now let me check World Bank for annual GDP and population:

World Bank data looks good. Annual GDP is ~638 billion EUR (plain LCU), population is ~5.5 million persons. Now let me search for wage series:

No wage series in IMF/IFS for Ireland. Let me check quarterly frequency and also search with broader terms:

No wage series, only labor market indices and unemployment rate. The ULC indices are not wages. Let me check Eurostat as a potential source for European wage data:

Eurostat API is not available. Let me try OECD as another potential source:

OECD is also unavailable. Let me check other IMF datasets for wage data:

The dataset listing is not working. Based on my comprehensive search, IMF/IFS doesn't publish a monthly wage series for Ireland. The only labor-related series are unemployment rates and ULC indices, which are not nominal wage levels. This is the correct situation to set wage_monthly to null.

Let me now emit the configuration with all verified series: