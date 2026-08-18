I'll research Japan's statistical sources systematically. Let me start with the macro channels, then focus heavily on the survey pass.

Good. Let me probe the key macro series:

All macro series confirmed. Japan's annual GDP is ~6.3e14 JPY, quarterly is ~1.5e8 in millions (= ~1.5e14 annualized). Now let me search for a monthly wage series:

The IMF wage index ends in 2019 and is an index (not level in JPY). Let me search for OECD wage data:

The IMF/IFS wage series is an index ending in 2019, which is not suitable. Japan's Ministry of Health, Labour and Welfare publishes the Monthly Labour Survey (Maitsuki Kinrou Toukei) with cash earnings in JPY, but it's not available on DBnomics. Let me set wage_monthly to null since there's no usable level series in LCU on DBnomics/World Bank.

Now let me focus on the **survey pass**. Japan has several key household surveys. Let me search for them:

This is very informative. Japan's microdata access is highly restricted through the e-Stat portal (e-stat.go.jp/microdata). The Labour Force Survey has anonymized data available through NSTAC (Statistics Center). Let me search more specifically for what can be downloaded:

Excellent. I can see that Japan's microdata system is very restrictive. Let me now search specifically for the "general-use microdata" (一般用ミクロデータ) which seems to be the one free path, and for any wage/income survey microdata:

Now I have a clear picture. Let me look at the "一般用ミクロデータ" (general-use microdata) which is freely downloadable - this seems to be synthetic/simulated data from aggregate tables, which the Statistics Center explicitly says "cannot be treated as empirical research results." Let me search for what surveys have free downloads and check whether any actual microdata can be automatically fetched:

Now let me try to access the NSTAC general-use microdata page to check if it can be fetched automatically. Let me also look at the "賃金構造基本統計調査" (Basic Survey on Wage Structure) which has wage microdata:

Let me try to list files on the NSTAC general-use microdata page to see if download URLs are directly accessible:

I now have a comprehensive picture of Japan's survey landscape. Let me understand what I've found:

1. **General-use microdata (一般用ミクロデータ)** - These are SIMULATED data reconstructed from aggregate tables, NOT real microdata. The Statistics Center explicitly states results cannot be treated as empirical research. Not usable.

2. **Anonymized microdata (匿名データ)** - Real anonymized data but requires academic research purpose, formal application, and fee payment. Available for: Labour Force Survey (1989-2023), National Survey of Family Income & Expenditure/NSFIE (1989-2014)/Zenkoku Kakei Kōzō Chōsa (2019), Employment Status Survey, Housing & Land Survey, Basic Survey on Wage Structure (2015-2019), Social Survey.

3. **Actual survey records (調査票情報)** - The real data, only available via onsite access or remote access under strict academic requirements with formal application through e-Micro system.

4. **JHPS/KHPS (Japan Household Panel Survey)** - University-based panel survey, available through LIS, requires registration.

Let me also check for the Keio JHPS data access:

Now I have a complete picture of Japan's survey landscape. Let me summarize what I've found:

**Key findings for Japan's household surveys:**

1. **All Japanese government microdata** (real data) requires formal application through the e-Stat/e-Micro system. There are three tiers:
   - **Anonymized data (匿名データ)** - available to academic researchers with fee payment
   - **Survey record data (調査票情報)** - onsite or remote access, more restrictive
   - **General-use microdata (一般用ミクロデータ)** - free but SIMULATED data, not real

2. **JHPS/KHPS** - Available to affiliated researchers via Keio University's PDRC with registration

3. **None of these** can be fetched unattended by a machine - all require human interaction (registration, application forms, academic affiliation verification).

Now let me run the dry_run_config to verify the macro channels work, with an empty surveys list and comprehensive survey_catalog:

The macro channels work perfectly. Japan's GDP per capita of ~4.7 million JPY (about $31k at current exchange) is correct. The pipeline builds successfully.

Let me verify the sanity check: Japan's 2024 nominal GDP is ~634 trillion JPY, population ~124 million, so GDP per capita ≈ 5.1 million JPY nominal. CPI rose from ~97 (2015) to ~118 (current), so real per capita in 2015 JPY ≈ 5.1M * (100/118) ≈ 4.3M. The pipeline's Q1 2025 figure of 4.69M is plausible (it's the flow rate for that quarter). This is consistent.

Now let me emit the final config: