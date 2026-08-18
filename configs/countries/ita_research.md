I'll research Italy's statistical sources systematically. Let me start with the macro channels, then focus on the survey pass.

Good. Let me probe the quarterly nominal GDP (SA) and monthly CPI:

All macro channels confirmed. Now let me search for a monthly wage series for Italy:

This is an index (value ~117) and stopped in 2020. It's not suitable — it's not a wage level in local currency, just an index. Let me search for something from ISTAT or Eurostat:

Labour cost indices are indices, not wage levels. The IMF series stopped in 2020 and is also an index. Italy doesn't seem to have an appropriate monthly nominal wage level series available. Let me set wage_monthly to null.

Now let me focus on the **survey pass** for Italy. Let me search for Italian household surveys:

This is very informative. Italy has several key surveys:
1. **Labour Force Survey (Forze di Lavoro)** - quarterly cross-sectional microdata, available since 2014 as "public use" files (micro.STAT) and since 2009 as "research files" (MFR)
2. **EU-SILC** - Income and Living Conditions survey, annual, 2004-2024
3. Research files require being an accredited research organization

Let me look into the public-use Labour Force Survey files:

Good. I can see there are multiple types of Italian microdata:
1. **Labour Force Survey (LFS/RCFL)** - public-use files (micro.STAT) from 2014, research files from 2009
2. **EU-SILC** - Income and living conditions, annual 2004-2024 
3. **Household Budget Survey (HBS)** - expenditure data

Let me try to find the actual download directory for the public-use LFS files:

I can see the download URL pattern uses `download.php?id=`. The LFS microdata file had id `/2/2021/2/Nota.pdf`. Let me try to directly access the LFS public-use file directory:

Key information: The public-use LFS (micro.STAT) is freely downloadable from Q1 2014 onwards. Let me look for the actual download URL pattern. The ISTAT uses a `download.php` URL with an `id` parameter. Let me try accessing the LFS public-use page directly to find the download links:

The LFS page at ISTAT is an HTML page that requires navigating to find download links. Let me try the known ISTAT download PHP structure for the LFS public-use files:

The ISTAT download portal returns 403, which might be because it's a PHP-served file that doesn't support range requests. Let me try a different URL pattern or check the Eurostat EU-LFS public microdata instead:

I've found that the ISTAT download URLs use a PHP endpoint that serves files via `download.php?id=` paths. For the HBS, the id was `/263/2019/02/Nota.pdf`. Let me try to access HBS and LFS data files directly. The IDs seem to be: `/2/` for LFS, `/263/` for HBS. Let me try accessing the actual LFS data file with a different structure:

Interesting — the first URL returned 200 (not 403), which means it's serving the file, but doesn't support range requests. The file *exists*, it just can't be inspected remotely by reading only the tail. Let me try probe_template to confirm files exist across multiple periods:

The download URL format is wrong. Let me search for the actual URL format used by ISTAT's download system:

Based on my research, I can see the situation clearly now:

1. **LFS micro.STAT (public use)**: Available from Q1 2014 to Q1 2026, freely downloadable from ISTAT's website. But the ISTAT download portal uses PHP-served URLs that don't support range requests and require scraping the HTML page to find specific links.

2. **LFS File per la Ricerca (research files)**: Q1 2009 to Q1 2026, but require being an accredited research entity.

3. **EU-SILC**: Annual, behind a request process.

4. **HBS (Household Budget Survey)**: Public use available from 2014, annual data.

Let me try to find the actual URL structure of the ISTAT downloads. The PHP served the `Nota.pdf` at `/2/2021/2/Nota.pdf`, so let me try a different file name for data:

The download.php returns HTML for any unknown path. The ISTAT portal requires navigating a web page to find the actual download links. Let me look at the Eurostat LFS public microdata instead, which might have a more accessible download structure:

I found it! Eurostat provides Italy's LFS public microdata at `https://ec.europa.eu/eurostat/cache/website/microdata/public-microdata-lfs/IT_PUF_LFS.zip`. Let me inspect this archive:

Excellent! I found the Eurostat public microdata LFS for Italy. It contains quarterly files from 2004Q1 to 2013Q4. However, I notice there's an important limitation: The Eurostat version says "Public microdata cannot be used for statistical inference about the wider population." Also, data only goes up to 2013. The column `INCDECIL` is an income decile, not actual income. This Eurostat public microdata is NOT suitable for our pipeline - it's anonymized training data, income is in deciles, and it stops at 2013.

Let me now focus on understanding what's available from ISTAT directly. The Italian page says: "Il 12 maggio 2026 sono stati aggiornati i file di microdati ad uso pubblico (2023), che forniscono informazioni sul reddito lordo dei dipendenti." - this means public-use files are freely downloadable and from 2023 onwards include gross income for employees. But earlier it said from Q1 2021, the survey provides gross employee income.

Let me also check the HBS (Household Budget Survey) on the ISTAT side:

The ISTAT pages don't expose direct download links in their HTML structure (it's dynamic JavaScript content). The download links are generated dynamically. Let me now try a known alternative download path pattern with the newer ISTAT website structure:

The ISTAT download system doesn't use a predictable URL pattern for the quarterly files. It requires scraping their page to get the actual download links (which are dynamically generated). 

Let me now compile my findings into the configuration. Based on my research:

**Summary of Italian Household Surveys:**

1. **Labour Force Survey (RCFL) - Public Use (micro.STAT)**: Q1 2014 to Q1 2026, freely downloadable. Contains gross income for employees from 2021 onwards (public use files for 2023 were updated in May 2026). However, the download system uses a PHP-served endpoint that requires scraping the HTML page to find actual download links. The Eurostat version stops at 2013 and has anonymized data.

2. **Labour Force Survey (RCFL) - Research Files (MFR)**: Q1 2009 to Q1 2026. Requires being a recognized research entity (Ente di ricerca riconosciuto dal Comstat or Eurostat).

3. **EU-SILC (Income and Living Conditions)**: Cross-sectional 2004-2024. Annual only. Research file access required.

4. **Household Budget Survey (HBS)**: 2014 onward, annual, public-use. Monthly fieldwork but annual releases.

5. **Eurostat EU-LFS Public Microdata**: Available for Italy (2004-2013 quarterly). But explicitly states cannot be used for statistical inference, and has anonymized income.

Now let me run the dry_run with the macro channels and no surveys (since the ISTAT portal requires scraping):

The macro channels build correctly. Italy's real GDP per capita of ~31,225 EUR is reasonable. Now let me finalize. Let me check if there's any way I can get the ISTAT download to work by trying to find the exact format — maybe the quarter numbers are different or the ID structure uses a different path:

I can see that the ISTAT system uses a consistent structure: `download.php?id=/SURVEY_ID/YEAR/SEQUENCE/FILENAME`. For the LFS it's survey ID 2, but the sequence number might not follow a simple q=1,2,3,4 pattern. There might be unique sequence numbers for each quarter file. Without being able to determine the exact URL structure from the outside, this requires scraping.

Let me also check if there's another survey I haven't found:

This is the Bank of Italy's **Survey of Household Income and Wealth (SHIW)** - an important biennial household survey. Let me check if its microdata is freely downloadable:

The Bank of Italy SHIW is another important survey. Let me check if its microdata is downloadable:

The Bank of Italy SHIW microdata is freely downloadable! Let me try to find the actual download URL:

Excellent! I found direct download URLs for the Bank of Italy SHIW. I can see:
- `storico_stata.zip` (historical database)
- `ind22_stata.zip` (2022 annual database)
- `ind20-stata.zip` and `ind20_stata.zip` (2020 annual database)

Let me inspect the historical database:

The SHIW 2022 data is downloadable as Stata files. However, this is a biennial survey (every 2 years) and the records are dated only to the survey year (2022, 2020, 2018, etc.). It's a very rich income/wealth survey but has only ~18 waves total (1977-2022) and is dated to the year only — not suitable for within-year estimation.

Now I have enough information to build the complete survey catalog and emit the configuration. Let me prepare the final config:

The configuration builds correctly. The real GDP per capita of ~31,225 EUR is reasonable for Italy. Now let me emit the final configuration: