I'll research India's statistical sources systematically. Let me start with the macro channels, then focus heavily on the survey pass.

Good. Let me probe the key series:

All macro channels verified. India's annual GDP is ~3.2e14 INR (lcu), so the quarterly values (~8.5e7) are in millions. Now let me search for wage series:

That's a minimum wage, not an average wage. Let me check if there's anything useful:

No official monthly nominal wage series exists for India in international databases. India doesn't publish a regular monthly average wage statistic. `wage_monthly` will be null.

Now let me focus on the survey pass. Let me search for India's household surveys:

Excellent! India has the PLFS (Periodic Labour Force Survey) on microdata.gov.in. Let me explore what's available for direct download and what other surveys exist:

The PLFS data is available on microdata.gov.in with "Public use data files" label. Let me try to access the download links directly:

Critical finding: The PLFS microdata requires login ("Login to access data"). But there's also a "related-materials" page with a zip file download for the quarterly data. Let me try to access those directly and also check for free-access PLFS quarterly data:

The microdata.gov.in site has SSL issues. The data says "Public use data files" and requires a free login to download. Let me try the actual download URLs for the PLFS related materials that appear to be directly accessible:

The site has SSL certificate issues (self-signed certificate) so my tools can't reach it. The site requires login (free registration) to download the actual microdata files. The "related materials" include documentation and a "txt2csv" tool, but the actual data is behind the login. Let me search for other sources and surveys:

Good. Now let me search for more India surveys and check the PLFS quarterly data structure more carefully:

Now I can see that PLFS has wage earnings data (daily wage variables per activity per day). The data files include person-level records with "wage earning for activity 1 on 7th day" etc. The annual file has data files named `perrv` (person revisit) and `perv1` (person visit 1). The data is behind a free registration login.

Let me also check the PLFS quarterly data structure more closely and look for other surveys:

Let me also look for the PLFS variable named "b6q9" (Earnings For Regular Salaried/Wage Activity) and check the overall structure of the quarterly PLFS data:

Now let me look at what the PLFS quarterly data variables look like in detail (to understand date assignment):

Now let me look for the PLFS data file structure more carefully. The data on the Vonter/india-plf-survey GitHub repo indicates it processes PLFS data into a clean parquet. Let me also check if there's any data dictionary visible on microdata.gov.in that shows the variables in the quarterly file:

I found crucial information from the MOSPI README file. The PLFS data contains "Quarter" and "Visit" variables. Each quarterly release contains fixed-width text files (FPER_FV.txt, FPER_RV.txt etc.) with record lengths of 319+1 and 275+1 for person files. The quarterly files date records to their quarter. Now I have a comprehensive picture. Let me now run the dry run config to validate what I have:

The key findings so far:
1. **PLFS** - Periodic Labour Force Survey (quarterly, from 2017): Unit-level data on microdata.gov.in, requires free registration login. Has wage/earnings variables. Records dated to quarter.
2. **HCES** - Household Consumption Expenditure Survey (2022-23 and 2023-24): Requires login.
3. **IHDS** - India Human Development Survey (2005, 2011-12): Available on ICPSR with free registration.
4. **NFHS** - National Family Health Survey (health-focused, not income-focused).
5. **NSS EUS** - Employment Unemployment Survey (legacy, superseded by PLFS).
6. **CMIE CPHS** - Consumer Pyramids Household Survey (commercial subscription required).
7. **AIDIS** - All India Debt and Investment Survey (periodic, on microdata.gov.in).
8. **SAS** - Situation Assessment of Agricultural Households (on microdata.gov.in).

The microdata.gov.in site has SSL certificate issues (self-signed cert), which means my tools cannot fetch files from it. The site requires a free login to download the actual data files. This means I cannot achieve `access: auto` for any of these surveys.

Now let me run the dry run to validate the macro channels:

Macro channels build correctly. Real GDP per capita ~152,000 INR makes sense (India's nominal GDP per capita is about 220,000 INR in 2024, divided by CPI rise since 2015 of about 1.5x → ~150,000 is reasonable).

Now I have all the information I need. The site microdata.gov.in has SSL issues and requires free registration. The PLFS is a wage-type survey (nominal_wage), not household income, but it does have quarterly records dated to the quarter, with earnings variables. However, I cannot configure it in the pipeline because:
1. The site has SSL errors preventing automated download
2. It requires login (free registration)

Let me compile the full survey catalog and emit the config: