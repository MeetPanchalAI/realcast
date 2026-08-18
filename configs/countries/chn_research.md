I'll research China's statistical sources systematically. Let me start with the macro series.

Good. Now let me probe the quarterly GDP and monthly CPI series:

Quarterly GDP is in millions CNY (31.8M × 4 ≈ 134.8 trillion, matching the World Bank annual figure). CPI is an index. Now let me search for wage series:

No monthly wage series in IMF/IFS for China. Let me search more broadly:

Let me check NBS datasets:

China doesn't publish a monthly nominal wage series through international data providers. NBS publishes annual average wages only. No monthly wage series is available. Now let me move to the survey pass.

Now I have a clear picture of China's surveys. Let me search for more specifically about the NBS microdata lab and also look for the Urban Household Survey and labor force surveys:

This is very informative. Now let me search specifically for CFPS and CGSS microdata access:

Excellent. Now let me search for a few more surveys - the China Health and Retirement Longitudinal Study (CHARLS) and the China Labor-force Dynamic Survey (CLDS):

Now I have a comprehensive picture. Let me try to access the CFPS data on PKU's open data platform to see if it can be downloaded:

Now I have a thorough picture of all China's household surveys. Let me do one more search for the China Household Income Project (CHIP) data access and CSS (Chinese Social Survey):

CHNS is openly available. Let me try to access its data to see if I can confirm automatic download:

CHNS data is hosted on UNC Dataverse. Let me check if it's truly open and try to list files:

The dataverse site seems to be behind a protection layer. Regardless, from the documentation CHNS is openly available. However, the key issue is that CHNS is a **panel survey** with waves every 2-3 years (1989, 1991, 1993, 1997, 2000, 2004, 2006, 2009, 2011, 2015), focusing on nutrition/health. It's not primarily an income survey, and waves are too infrequent for a sub-annual nowcast.

Now I have enough information to compile the full picture. Let me now run a dry_run_config to verify the macro channels:

The macro channels are working. The latest real per capita is ~85,482 CNY which makes sense for China (nominal GDP per capita ~97,000 CNY divided by CPI rise since 2015 ≈ 1.13). Now let me compile the final configuration with a thorough survey catalog.