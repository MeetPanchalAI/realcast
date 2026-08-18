I'll research statistical sources for Indonesia systematically. Let me start by enumerating IMF/IFS series for quarterly GDP and monthly CPI.

I found the key series. Now let me probe the nominal GDP series (both SA and NSA variants) and the CPI index:

All three series look good. The quarterly GDP values around 5.6e9 represent millions of IDR, so annual GDP would be ~22e15 IDR which is correct for Indonesia (around 22 quadrillion IDR). The seasonally adjusted series has more observations (from 1990) vs NSA (from 2008), so SA is preferable. The CPI is a proper index around 176.

Now let me check World Bank for annual GDP and population:

Population works, but the World Bank nominal GDP series failed. Let me try with annual GDP from IMF/IFS as an alternative:

The annual IMF/IFS series works. The value 22.1e9 in millions of IDR = 22.1e15 IDR, which is correct for Indonesia's ~$1.3 trillion economy.

Now let me search for wage series:

No monthly wage or earnings series in IMF/IFS for Indonesia. Let me check quarterly and annual as well, and also look for labor cost indices:

No wage series in IMF/IFS for Indonesia. Let me check if OECD might have data for Indonesia:

Let me try listing providers or search for wage data in different ways:

No wage series in IMF/IFS for Indonesia at any frequency. Indonesia (as a non-OECD country) typically doesn't have standardized wage series in international databases. The national statistics office (BPS - Badan Pusat Statistik) publishes wage data from Sakernas surveys, but this isn't available through standard API sources.

Let me verify my findings and prepare the configuration. I have:

1. **Quarterly Nominal GDP (SA)**: `IMF/IFS/Q.ID.NGDP_SA_XDC` - verified, in millions IDR
2. **Annual Nominal GDP**: `IMF/IFS/A.ID.NGDP_XDC` - verified, in millions IDR  
3. **Population**: `SP.POP.TOTL` from World Bank - verified, in persons
4. **Monthly CPI**: `IMF/IFS/M.ID.PCPI_IX` - verified, index
5. **Monthly Wage**: None available in IMF/IFS

Now I'll emit the configuration: