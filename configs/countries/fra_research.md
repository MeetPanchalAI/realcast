I'll research France's statistical sources systematically. Let me start with the macro channels (GDP, CPI, population, wages) and then focus heavily on the survey pass.

Good. Let me probe the key series:

All macro channels confirmed. Now let me search for wage series:

The IMF wage series stopped in 2016 and is an index, not a level. Let me search for something from INSEE or OECD:

INSEE datasets endpoint is failing. Let me try OECD for wages:

The IMF wage series ended in 2016 and is an index (not a level in EUR). France's INSEE publishes quarterly wage indices (ICT-Salaires) but no monthly nominal wage level series that I can verify through DBnomics. I'll set wage_monthly to null.

Now let me focus on the **survey pass**. Let me search for France's household surveys:

Excellent! I can see:
1. **Enquête Emploi en Continu (EEC)** - Labour Force Survey - annual "fichier détail" (public), quarterly via CASD (restricted)
2. **ERFS** - Enquête Revenus Fiscaux et Sociaux - restricted
3. **SRCV** - EU-SILC French component - restricted

The EEC fichier détail seems open. Let me search for it on data.gouv.fr and try to find the actual download URLs:

Important findings. I can see:
1. **EEC (Enquête Emploi en Continu)** - annual fichier détail is publicly available (CSV/Parquet), but it's annual mean data, not quarterly
2. **DADS/Base Tous Salariés** - wage microdata published as fichier détail
3. **ERFS** - restricted, needs CASD
4. **SRCV** - restricted
5. **Recensement (Census)** - available but no income data

The key issue with the EEC fichier détail is it's **annual** (pooled from all quarters), so it won't have within-year dating. Let me check whether the quarterly micro-data is available:

Key findings so far:
- **EEC fichier détail**: annual pooled data (no quarterly sub-file publicly available - quarterly only via CASD with special authorization)
- **Base Tous Salariés (BTS)**: annual fichier détail with wages, publicly downloadable

Let me now look more closely at the EEC. The documentation says "results are expressed as annual average" — this is critical. However, the EEC is a continuous survey interviewing throughout the year. The question is whether the public fichier détail contains a quarter variable. Let me try to inspect the actual files:

I can see the EEC variable dictionary. Importantly, in the 2022 version, I see variables like ACTEU, AGE6, etc., but I need to check if there's a TRIM (quarter) variable. The PDF shows column names but the key question is whether there's a quarter identifier. Let me try to download the actual file to check:

Critical insight: The EEC is a continuous survey (collected every week of the year), but the **public fichier détail** only carries annual data with annual weights (EXTRIAN). The **quarterly** version requires access through CASD (secure data access centre). The public file has no TRIM variable visible in the dictionary excerpts.

However, let me check if perhaps an older format (pre-2021 refonte) includes a quarter variable, and also look at the actual download URLs. Let me try to directly access one of these files:

Now I have a comprehensive picture of French surveys. Let me try to directly access the EEC file to check its columns. The INSEE probably uses a URL pattern for downloads. Let me try the data.gouv.fr approach:

I can see that data.gouv.fr has resource links. Let me try to inspect one of them directly. The key link from the listing is the first resource which should be the most recent:

Let me try to access the file through a different URL pattern. The INSEE serves files on its site but often blocks range requests. Let me try the older format files which might be simpler:

The INSEE website blocks range requests. Let me try an older file or check if the file naming convention works differently:

Now I have a clear picture. Let me check the EEC older (2019) dictionary more closely - it mentioned TRIM variable. Let me look at what variables exist in older EEC files and at the BTS:

Based on my research, I can see that:
1. The **public** EEC fichier détail (post-2021 refonte) has 73-83 variables without a TRIM/quarter variable — the weight EXTRIAN is annual. This is key: the public file is annual-level only.
2. The quarterly EEC data (with quarter variable TRIM) is only available through CASD (secure access) or Quételet-Progedo (for researchers).
3. The pre-2021 EEC had a TRIM variable in the public file (older format with 124 variables in 2020).

Let me check the older 2019/2020 file which reportedly had 124 variables - it may still have TRIM:

The INSEE server blocks range requests (returns 500). This means I cannot use `inspect_archive` on INSEE files. However, based on my thorough research, I have enough information to build a comprehensive survey catalog.

Let me now look at additional surveys for France:

Now I have a comprehensive picture. Let me check the Eurostat LFS public microdata for France:

Excellent. Now I have a very complete picture. The Eurostat public LFS microdata is indeed quarterly but explicitly states "cannot be used for statistical inference about the wider population" — the weights are perturbed. Also, it requires a research proposal for actual scientific use files.

Now let me consolidate what I know about French surveys:

1. **EEC (Enquête Emploi en Continu)** - The public fichier détail is ANNUAL only (weight: EXTRIAN). Quarterly available only via CASD. The public file has no income/wage variable in the recent editions (2022+). The older editions (pre-2021) had a TRIM variable.

2. **Base Tous Salariés (BTS)** - Wage data, annual, public fichier détail with wages. Annual only.

3. **ERFS (Enquête Revenus Fiscaux et Sociaux)** - Income, restricted access (CASD/Quételet-Progedo).

4. **SRCV (EU-SILC France)** - Income & living conditions, restricted.

5. **BDF (Budget de Famille)** - Expenditure, every ~5 years, restricted.

6. **EU-LFS public microdata** - Quarterly, but "cannot be used for statistical inference", noise added.

7. **Enquête Patrimoine** - Wealth, every ~6 years, restricted.

The critical realization is that **none** of the publicly-available French surveys has both (a) sub-annual dating, (b) income/wage data, and (c) open download. The EEC fichier détail is open and has quarterly data from pre-2021, but wage variables were removed in the newer (2022+) editions.

Let me check if older EEC files (2019, 2020) had wage variables:

Based on all my research, I now have a comprehensive understanding of France's survey landscape. Let me now run the dry_run to validate the macro channels and then emit the config. The key findings for surveys are:

1. **The public EEC fichier détail (2022+)**: Open, annual, but NO quarter variable and NO income/wage variable in the post-2021 editions. Contains employment status but not wages. Weight: EXTRIAN. Unusable for this pipeline.

2. **The public EEC fichier détail (2003-2020)**: Open, annual, had a TRIM (quarter) variable AND wage variables (SALRED, salary). However, these are now historical — the series stopped at 2020 with the refonte.

3. **Base Tous Salariés (BTS)** fichier détail: Open, annual, contains wages (net monthly salary) but dated only to the year. Can't provide within-year shape.

4. **ERFS, SRCV, BDF, Patrimoine**: All restricted (CASD/Quételet-Progedo).

5. **Eurostat EU-LFS public microdata**: Quarterly, but explicitly "cannot be used for statistical inference" and has perturbed weights.

Given these constraints, France has no openly downloadable survey that combines:
- Sub-annual dating (quarter or finer)
- Income/wage data
- Valid weights for inference

The `surveys` array will be empty, but the `survey_catalog` will be populated with all surveys found.

Let me now run the dry_run with the macro channels:

The macro channels build correctly. Real GDP per capita of ~36,000 EUR (base 2015) looks right for France. Now let me emit the final config with the comprehensive survey catalog: