I'll research Germany's statistical sources systematically. Let me start with the macro channels, then focus heavily on the survey pass.

Good. Let me probe the key series:

All macro channels verified. Quarterly GDP ~1.1 million = millions of EUR (annual ~4.4 trillion). Now let me search for a wage series:

Let me look at one of the DESTATIS monthly manufacturing datasets for a gross wage series:

The Labour Cost Index is an index, not a wage level. Let me check if there's a nominal wage level series anywhere:

Germany doesn't publish a monthly nominal wage level series (Destatis publishes quarterly earnings, and what's available on DBnomics are indices rather than levels). I'll set wage_monthly to null.

Now let me focus on the **survey pass**. Germany's main household/income/labour surveys are:
1. **Mikrozensus** - annual labour force survey (includes income questions)
2. **SOEP** (Socio-Economic Panel) - longitudinal panel from DIW
3. **EVS** (Einkommens- und Verbrauchsstichprobe) - income & expenditure, every 5 years
4. **EU-SILC / Leben in Europa** - annual income survey (from Destatis)
5. **IEB/SIAB** - employment register data from IAB

Let me search for their microdata availability:

Now let me search for the EVS and EU-SILC:

Now let me look for the EU-LFS public microdata and the Eurostat public SILC files, which might be openly downloadable:

Key finding: The EU-SILC "public microdata" files are **fully synthetic** (simulated data) and cannot be used for statistical inference. The real EU-SILC and EU-LFS require registration with Eurostat. 

Now let me check the Eurostat LFS public microdata — these are real (not synthetic) but with statistical disclosure control. Let me see if they're actually downloadable:

Now let me look at the EU-LFS public microdata actual download location and check if quarterly files for Germany are accessible:

The LFS public microdata uses "traditional statistical disclosure control methods such as global recoding, local suppression and addition of noise" but explicitly says "cannot be used for statistical inference about the wider population." This means we can't use them for actual estimates.

Let me check if there are direct download URLs for the EU-LFS public microdata anyway, and also look into Eurostat's bulk download for the actual files:

Excellent! I found the DE_PUF_LFS.zip file! Let me inspect it. This is the **public use file** of the EU-LFS for Germany. While it says "cannot be used for statistical inference" (due to disclosure control noise), let me check what's inside:

This is valuable. The file contains quarterly data with QUARTER, REFYEAR, REFWEEK, and INCDECIL (income decile). However, I notice this is only 2013 data and there's no actual income variable (just INCDECIL which is a decile, not an amount). Also the file explicitly states it cannot be used for statistical inference. Let me note this limitation and check if there's a wage/income variable:

The key issue: the LFS public microdata has `INCDECIL` (income decile, not a continuous income value) and is a disclosure-controlled file that "cannot be used for statistical inference about the wider population." This is NOT usable for our pipeline.

Now let me check if Germany's national Mikrozensus is actually downloadable anywhere directly. Since the Mikrozensus requires a contract with the Forschungsdatenzentrum, let me check the SIAB (Sample of Integrated Employer-Employee Data) from IAB:

Both IAB SIAB and PASS require registration and a contract with the FDZ (Forschungsdatenzentrum). The campus files are highly anonymized and "not eligible for valid substantial analysis."

Let me also check the LFS public microdata file more carefully - it only has 2013 data and no income. But more importantly, let me note that the EU-LFS says that the LFS public microdata "are protected using traditional statistical disclosure control methods such as global recoding, local suppression and addition of noise" — unlike EU-SILC's synthetic data, the LFS public data IS real data with noise added. But it only says it has `INCDECIL` (decile). Let me check if it has actual earnings. Also, there's only one year (2013) in this file.

Let me check if there's a way to get more quarters from the LFS public microdata directory:

The directory isn't listable. The LFS public microdata for DE only has 2013 data (one year), has only `INCDECIL` (income decile, not a continuous income variable), and the disclaimer says it cannot be used for statistical inference. This is NOT usable.

Let me now summarize what I know about each German survey and complete the catalog. Let me also check the Verdiensterhebung (earnings survey) since 2022 which replaced the Verdienststrukturerhebung as a continuous survey:

Key findings:
1. **Mikrozensus**: Since 2005, interviews are distributed evenly across all calendar weeks. The SUF (Scientific Use File) data includes a calendar week reference (REFWEEK/Berichtswoche). The data is available sub-annually (continuously sampled). But it requires a formal contract with the Forschungsdatenzentrum (FDZ), costs €250 per year, and requires special data security measures.

2. **Verdiensterhebung** (since 2022): Monthly collection about earnings. The FDZ only provides April data for research. It's on-site access only (no download) according to the B2FIND entry.

Now I have enough information to compile the complete survey catalog. Let me do the dry run with the config:

The macro config builds successfully. Real GDP per capita of ~€41,576 is very reasonable for Germany (nominal GDP per capita ~€52k, deflated by CPI rise since 2015). Let me now emit the final configuration: