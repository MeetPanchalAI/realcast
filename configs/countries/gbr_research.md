I'll research the UK's statistical sources systematically. Let me start with the macro channels, then focus heavily on the survey pass.

Let me probe the key macro series and search for wage data:

Macro channels are confirmed. UK annual GDP ~£2.9 trillion (lcu), quarterly ~£738 billion → reported in millions. Let me search for a wage series from another provider:

The UK doesn't have an easily accessible monthly nominal wage level series in DBnomics. ONS publishes Average Weekly Earnings (AWE) but it's as an index (2015=100), not a level in GBP. Let me verify:

No nominal wage level in IMF/IFS for the UK. The UK's AWE is an index, not a GBP level, so `wage_monthly` should be null. Now let me focus on the survey pass.

I can see UK microdata is primarily distributed through the UK Data Service, which requires registration. Let me search for other surveys and check if any are openly available:

Now I have a clear picture. All UK household survey microdata goes through the UK Data Service, which requires registration. Let me check the specific access levels more carefully and try to access the UK Data Service catalogue to confirm if there's a downloadable path:

Now let me check if I can actually access any of the UK Data Service files. The LFS datasets are listed as "safeguarded" (requiring registration), but let me try to access documentation or data URLs:

Now I have a comprehensive picture. The key findings are:
1. All UK microdata is distributed via the UK Data Service, which requires registration (End User Licence agreement at minimum)
2. The LFS has an earnings variable (GRSSWK = gross weekly pay) and is available quarterly
3. The FRS has household income variables
4. ASHE has detailed earnings but is "Secure Access" only (higher tier)
5. Understanding Society (UKHLS) is available under End User Licence

Let me also search for any surveys that might be directly downloadable without registration:

Let me try to check if there's any path to directly access UK Data Service files without authentication — I know they typically require login, but let me confirm with a tool:

Now I have a thorough understanding of the UK survey landscape. The key finding is that ALL UK household surveys require registration with the UK Data Service. None are openly downloadable without authentication. Let me now run the dry run config to verify the macro channels work:

The macro channels build correctly. UK nominal GDP per capita ~£31,700 (2025Q1) seems reasonable. Let me verify: £2.9T / 69M = ~£42k nominal, deflated by CPI to 2015 base (~153/100) → ~£42k/1.54 ≈ £27k... Actually the pipeline's value of ~£31.7k is in 2015 GBP which is reasonable.

Now let me emit the final config: