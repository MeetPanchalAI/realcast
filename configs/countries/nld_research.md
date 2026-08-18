I'll research statistical sources for the Netherlands. Let me start by enumerating IMF/IFS series for quarterly GDP and monthly CPI.

I found the candidates. Let me probe the nominal GDP series (both SA and NSA) and the CPI index:

Excellent! All three series look good:
- Quarterly nominal GDP (SA): ~290,000 million EUR per quarter ≈ 1.16 trillion EUR annually - correct magnitude for Netherlands
- Quarterly nominal GDP (NSA): same magnitude, also valid
- Monthly CPI: index around 148 - looks right

Now let me probe the World Bank sources for annual GDP and population:

Both World Bank series look correct:
- Annual nominal GDP: ~1.18 trillion EUR - matches Netherlands
- Population: ~18 million persons - correct for Netherlands

Now let me search for wage series in IMF/IFS:

I see there's a wage rates index (LWR_IX). Let me probe it to check if it's usable:

This wage series is an INDEX (value ~123), not a wage level in local currency. Also, it ends in March 2021, making it quite stale. According to the instructions, an index is NOT a wage level in local currency. Let me check if there are any other wage sources or if Eurostat might have something:

Let me check the OECD for wage data:

The dataset listings are having issues. Let me try checking quarterly wage data in IMF/IFS:

All the wage-related series in IMF/IFS are either indexes (LWR_IX) or unit labor cost indexes (ULC_IX), neither of which is a nominal wage level in local currency. Let me search more broadly for any other potential wage sources:

No compensation series found either. Let me check annual wage data:

All the wage data available for Netherlands in IMF/IFS is in index form (LWR_IX), not nominal wage levels in local currency. According to the instructions, an index is NOT acceptable as a wage level in local currency.

Let me verify I have all the required series probed and ready, then emit the configuration with wage_monthly set to null:

Based on my research:
1. **Quarterly nominal GDP (SA)**: `IMF/IFS/Q.NL.NGDP_SA_XDC` - ~290,000 million EUR per quarter, seasonally adjusted ✓
2. **Annual nominal GDP**: `NY.GDP.MKTP.CN` from World Bank - ~1.18 trillion EUR ✓
3. **Population**: `SP.POP.TOTL` from World Bank - ~18 million persons ✓
4. **Monthly CPI**: `IMF/IFS/M.NL.PCPI_IX` - index around 148 ✓
5. **Monthly wage**: No suitable series found - only index data (LWR_IX) is available, which is NOT a wage level in local currency