I'll research statistical sources for South Korea. Let me start by enumerating IMF/IFS series for quarterly GDP and monthly CPI.

I found quarterly nominal GDP candidates and monthly CPI. Let me probe the key series:
- Q.KR.NGDP_SA_XDC (nominal GDP, seasonally adjusted)
- Q.KR.NGDP_NSA_XDC (nominal GDP, not seasonally adjusted)
- M.KR.PCPI_IX (CPI index)

I'll also search for wage series at the same time.

I found quarterly nominal GDP series - both seasonally adjusted (SA) and not seasonally adjusted (NSA). The SA version looks good with data through 2025Q1. The values around 650 million suggest it's in millions of KRW. South Korea's annual GDP is roughly 2,100 trillion KRW (~2.1e15 KRW), so quarterly would be about 500 trillion KRW. The value 650,046,500 in millions means 650 trillion KRW, which makes sense.

For wages, I found M.KR.LWR_IX which is a wage index, not a wage level in local currency. Let me probe it to confirm, and also check World Bank for population and annual GDP.

Excellent! Let me analyze the results:

1. **Quarterly GDP (IMF/IFS Q.KR.NGDP_SA_XDC)**: Values around 650 million in millions of KRW = ~650 trillion KRW quarterly. Annual World Bank shows ~2,556 trillion KRW, so quarterly ~640 trillion checks out. Unit is `lcu_millions`.

2. **Annual GDP (World Bank NY.GDP.MKTP.CN)**: Value of 2,556,857,400,000,000 for 2024. This is 2,556 trillion KRW, so the unit is plain `lcu` (not millions).

3. **Population (World Bank SP.POP.TOTL)**: ~51.7 million. Unit is `persons`.

4. **CPI (IMF/IFS M.KR.PCPI_IX)**: Index around 135. Unit is `index`.

5. **Wage (IMF/IFS M.KR.LWR_IX)**: This is an INDEX (values ~138-149), NOT a wage level in local currency. It also ends in 2022-04, which is quite stale. An index is not suitable for a nominal wage series.

Let me search for other potential wage data sources. I'll check OECD for wage data.

OECD is not available through DBnomics. Let me check if there are other wage-related series in IFS for South Korea with different search terms.

The only wage-related series in IMF/IFS for South Korea is the wage index (LWR_IX) and its percentage changes. There's no nominal wage level series in local currency.

The wage index (M.KR.LWR_IX) is:
1. An INDEX, not a wage level in KRW
2. Data ends in April 2022 (stale)

Per the instructions, an index is NOT a wage level in local currency, so I should set `wage_monthly` to null.

Let me verify my understanding of the unit for the quarterly GDP. The quarterly value is ~650 million (in the source). If the series is in "millions of KRW", then:
- 650,000,000 million KRW = 650 trillion KRW per quarter
- Annual = ~2,600 trillion KRW

World Bank shows annual GDP as ~2,556 trillion KRW (in plain LCU), which matches. So the quarterly series unit is `lcu_millions`.

Now I have all the verified series. Let me emit the configuration.