I'll research statistical sources for Saudi Arabia. Let me start by enumerating IMF/IFS series for quarterly GDP and monthly CPI.

I found:
- Quarterly nominal GDP: `Q.SA.NGDP_NSA_XDC` (not seasonally adjusted, no SA version available)
- Monthly CPI: `M.SA.PCPI_IX`

Let me probe these series and also check for wage data:

Quarterly GDP and monthly CPI probed successfully. No wage series found in IMF/IFS. Let me probe the World Bank series for annual GDP and population, and also search for wages in other potential datasets:

All World Bank series probed successfully. Let me also check for any quarterly seasonally adjusted GDP series more broadly (in case I missed something) and look for wage data through other providers:

Let me verify: there's only a non-seasonally adjusted nominal GDP series for Saudi Arabia (Q.SA.NGDP_NSA_XDC). The SA suffix in this case refers to Saudi Arabia, not "Seasonally Adjusted". Let me also check the quarterly series more broadly for labor/employment data:

No wage series found in the labor market data. Let me also check for any available data using different search terms:

No wage/salary/compensation data found. Now I have all the information I need:

**Summary of findings:**
1. **Quarterly GDP**: `IMF/IFS/Q.SA.NGDP_NSA_XDC` - Nominal GDP, not seasonally adjusted, in SAR millions (latest ~1.18 trillion quarterly = ~4.7 trillion annual, matching World Bank annual data of ~4.7 trillion)
2. **Annual GDP**: World Bank `NY.GDP.MKTP.CN` - ~4.78 trillion SAR in LCU (plain units)
3. **Population**: World Bank `SP.POP.TOTL` - ~37 million persons
4. **Monthly CPI**: `IMF/IFS/M.SA.PCPI_IX` - Index, value ~137
5. **Wage**: No monthly nominal wage series found in IMF/IFS for Saudi Arabia

Let me emit the configuration: