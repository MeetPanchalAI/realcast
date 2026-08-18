I'll research Germany's statistical sources systematically. Let me start with the macro channels, then focus on the survey pass.

Good. Let me probe the key macro series:

All macro series verified. Now let me search for a monthly wage series for Germany:

No monthly wage series found on DBnomics for Germany. Germany's Destatis publishes quarterly earnings data, not monthly. I'll set wage_monthly to null. Now let me focus on the survey pass.

Now let me search for the EU-LFS public microdata actual download URLs:

Now let me look for the EU-LFS public microdata actual file URLs and check what data is available for Germany:

I found the EU-LFS public use file for Germany. Let me inspect it:

I found the EU-LFS public use file for Germany. But this is a "public microdata" file - it's disclosure-protected data for training purposes only, and the Eurostat page says "Public microdata cannot be used for statistical inference about the wider population." Also, this file has only 2013 data (one year). Let me check if it has income/earnings data. I see `INCDECIL` (income decile) but no actual wage or income amount. This is not usable for our pipeline.

Let me also check what the `COEFF` column means (likely the weight) and whether there's any wage info. The LFS PUF has `INCDECIL` only - an income decile, not a level. This won't work.

Let me now search for other German surveys that might be more suitable:

Now let me check a critical aspect: the EU-LFS public use file I found only has 2013. Let me also check for the EU-SILC public microdata for Germany:

Let me now look at the EU-LFS PUF file more carefully. The key issue is: (1) it only has 2013 data, (2) INCDECIL is just a decile not a level, and (3) PUF is disclosure-protected. Let me also check the SILC PUF:

Now I have a comprehensive picture of Germany's survey landscape. Let me check a few more details about what actually exists as LFS data:

Now I have a comprehensive understanding of Germany's survey landscape. Let me summarize what I've found:

1. **EU-LFS Public Microdata (Eurostat)**: Available for Germany (DE_PUF_LFS.zip), but only contains 2013 data, uses disclosure protection methods (noise, suppression), and only has INCDECIL (income decile) not actual income amounts. Cannot be used for statistical inference. NOT usable.

2. **Microcensus (Mikrozensus)**: Germany's main 1% population survey (annual, ~810,000 respondents). Includes income variables but requires formal application to the Forschungsdatenzentrum (Research Data Centre). Researchers must be at an EU institution. €250/year fee. Annual only, with interview date at the quarter level since 2020.

3. **SOEP (Socio-Economic Panel)**: Major longitudinal study since 1984 by DIW Berlin. Requires signed data distribution contract. Has detailed income data. Annual waves, interview month recorded.

4. **EVS (Einkommens- und Verbrauchsstichprobe)**: Expenditure survey, conducted every 5 years (~60,000 households). Requires application to FDZ. 

5. **IAB PASS**: Panel study on labour market and social security, annual. Requires application to FDZ of the IAB.

6. **EU-SILC**: Now integrated into the Microcensus from 2020. Scientific use files via Eurostat require research proposal approval.

7. **Verdiensterhebung (Earnings Survey)**: Monthly since January 2022, but microdata access is via the FDZ with formal application.

None of these are available for unattended download without a contract/application. Let me now run the dry run with the macro channels and empty surveys to confirm the config works:

The macro channels build correctly with a GDP per capita of ~41,576 EUR in 2025Q2, which is very reasonable for Germany. Let me now emit the final configuration: