I found relevant candidates:
- Quarterly nominal GDP: `Q.RU.NGDP_NSA_XDC` (not seasonally adjusted)
- Monthly CPI: `M.RU.PCPI_IX`

Note that there is also a real GDP series (`NGDP_R_NSA_XDC`) which I will NOT use. Let me probe the nominal GDP and CPI series, then check for World Bank data and wage series:

All four main series are verified. Let me analyze the units:

1. **Quarterly nominal GDP** (`IMF/IFS/Q.RU.NGDP_NSA_XDC`): Latest value ~47.7 million. Russia's annual nominal GDP is around 200+ trillion RUB (as confirmed by World Bank ~202 trillion for 2024). So quarterly values of ~50 million indicate this is in **millions of RUB** (lcu_millions). This is not seasonally adjusted.

2. **Monthly CPI** (`IMF/IFS/M.RU.PCPI_IX`): Latest value ~278 - this is an **index**.

3. **Annual GDP** (World Bank `NY.GDP.MKTP.CN`): Latest value ~202 trillion - this is in plain **local currency** (RUB).

4. **Population** (World Bank `SP.POP.TOTL`): Latest value ~143.5 million - this is in **persons**.

No wage series found in IMF/IFS for Russia (no matches for WAGE or EARN). Let me search in other datasets for wages:

OECD is not available. Let me check if there might be wage data in other IMF datasets, or try checking for seasonally adjusted GDP:

No seasonally adjusted nominal GDP for Russia exists - only NSA (not seasonally adjusted). The quarterly GDP I have is `Q.RU.NGDP_NSA_XDC` which is correct.

IMF/IFS has no wage series for Russia. Let me check if there's wage data from other providers or Eurostat (though Russia may not be covered there):

The list_datasets function is having issues, but that's okay. I've already checked IMF/IFS monthly series for WAGE and EARN and found no matches for Russia. Russia is not an EU/EEA member, so Eurostat is unlikely to have its wage data anyway.

Let me now summarize and emit the configuration:

**Summary of verified series:**

| Measure | Source | Code | Unit | SA |
|---------|--------|------|------|-----|
| Quarterly nominal GDP | IMF/IFS | Q.RU.NGDP_NSA_XDC | lcu_millions | No |
| Annual nominal GDP | World Bank | NY.GDP.MKTP.CN | lcu | N/A |
| Population | World Bank | SP.POP.TOTL | persons | N/A |
| Monthly CPI | IMF/IFS | M.RU.PCPI_IX | index | N/A |
| Monthly wage | N/A | None found | N/A | N/A |