I'll research Argentina's statistical sources systematically. Let me start with the macro channels, then focus on the survey pass.

Good. Let me probe the key series:

The CPI from IMF/IFS has no observations. Let me search for an alternative CPI and check the wage series:

Let me probe the wage index and search for Argentina's CPI in the IMF CPI dataset:

The wage index ends in 2015 - not useful. Let me probe the IMF CPI dataset series and search for a more recent wage:

The CPI from IMF/CPI starts 2016-12 and is current. Now let me look for a wage series from Argentina's national sources:

No monthly wage series available in DBnomics for Argentina. The IMF/IFS one ended 2015. Let me now focus on the survey pass.

Good. I can see EPH microdata is available. Let me look at the R package source code to understand the URL pattern, and also check INDEC's FTP:

The FTP-style URL returns an HTML page (not a directory listing). This is a signature that I need to use probe_template. Let me check the URL convention from the R package and the web search results. The pattern appears to be something like `EPH_usu_{q}_Trim_{y}_txt.zip`. Let me first try to inspect a known archive:

Excellent! The archive is accessible and contains individual-level data with semicolon-delimited CSV. I can see key columns: `ANO4`, `TRIMESTRE`, `IPCF` (per-capita family income), `PONDERA` (weight), `PONDIH` (household weight), `CH04` (sex), `CH06` (age). Let me now probe the template across the full range:

33 quarters from 2017Q2 to 2025Q2 are confirmed. Now let me also look for the older periods which may have a different naming convention:

Now I have a good picture of the EPH. The old site mentions bases from 2016 onward with the current naming. Let me now search for other Argentine surveys to complete the catalog:

I can see there's also an "EPH Total Urbano" (formerly EAHU) and the ENGHo. Let me also check for the EAHU microdata:

Now let me also check if the EPH Total Urbano (annual, Q3 only) is accessible:

Let me try to access the ENGHo microdata and also check the EPH Total Urbano with probe_template:

The INDEC server doesn't support range requests for those URLs. Let me try the older site or other naming conventions for EPH Total Urbano. Based on the web search, it seems these are available but may have a different naming pattern. Let me focus on the main EPH which is confirmed working. Let me also check the ENGHo base on the site:

Now I have a comprehensive picture. Let me verify the details of the EPH file I already inspected. The file has:
- `IPCF` = ingreso per capita familiar (per-capita household income)
- `PONDIH` = household weight for income
- `ANO4` = year
- `TRIMESTRE` = quarter
- `CH04` = sex
- `CH06` = age

This is perfect for our pipeline. Let me now run a dry_run_config with the EPH survey configured:

The dry run passes perfectly. The EPH survey is fully configured with 33 quarters, 46,086 records in the newest period, all columns found, and it reaches past the anchor. Let me now emit the final configuration with a complete survey catalog: