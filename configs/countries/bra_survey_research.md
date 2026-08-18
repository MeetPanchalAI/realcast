I'll research Brazil's statistical sources systematically. Let me start with the macro channels, then focus heavily on the survey pass.

Good. Let me probe the key series:

All macro series verified. Now let me check for a monthly wage series:

No monthly wage series found in IMF/IFS or DBnomics. Brazil's IBGE publishes average earnings from PNAD Contínua but it's not in a standard macro aggregator as a simple series. I'll set wage_monthly to null.

Now let me focus on the **survey pass** — the key reason for this run. Let me search for Brazil's household surveys:

Excellent! I can see the PNAD Contínua trimestral microdata on IBGE's FTP. Let me now list the actual data files:

The data is organized by year subdirectories. Let me look inside one year to see the file naming:

I can see the files. The naming pattern is `PNADC_QQyyyy` with an optional revision suffix like `_20250815`. Let me check a few more years and verify the pattern extracts periods:

Now let me verify that period extraction works by applying a pattern. The files are nested under year subdirectories, but the pattern captures q and y from the filename:

Pattern works. Now let me inspect an archive to see the columns:

It's a fixed-width file. I need the input layout from the documentation directory. Let me get that:

I need to find the per-capita income variable. Let me search for it:

The filter is exact. Let me look for all VD variables:

The VD5xxx series (household income variables) are not in the quarterly file - they're in the annual supplement. Let me check what income-related columns exist in the quarterly basic file:

Let me understand which variables are available. VD4019 is "Rendimento mensal habitual do trabalho principal para pessoas de 14 anos ou mais de idade" (usual monthly earnings from main job) and VD4020 is "Rendimento mensal efetivamente recebido de todos os trabalhos" (effective monthly earnings from all jobs). Let me also check for demographic columns:

Now I have all the columns I need. Let me understand the structure:
- **Ano** [1,4]: Year
- **Trimestre** [5,1]: Quarter (1-4)
- **UF** [6,2]: State code
- **V1028** [50,15]: Survey weight
- **V2007** [95,1]: Sex
- **V2009** [104,3]: Age
- **V2010** [107,1]: Race/color
- **VD3004** [405,1]: Education level
- **VD4001** [409,1]: In labor force
- **VD4002** [410,1]: Employed/unemployed
- **VD4019** [444,8]: Usual monthly earnings from main job
- **VD4020** [452,8]: Effective monthly earnings from all jobs

This is a person-level file (one row per person). VD4020 is individual earnings from all jobs - exactly what we want for a nominal_wage measure. It's individual earnings, not household income.

Now let me search for more surveys in Brazil:

I've identified four main surveys. Let me also check for CadÚnico and other social data. Now let me verify the PNAD Contínua Annual (which has household income VD5xxx variables):

Good. The annual file is once per year - not usable for sub-annual dating. Now let me look at the PME (discontinued but monthly):

PME ran from 2002 to 2016. But it was discontinued in 2016 - superseded by PNAD Contínua. Let me check the POF (expenditure survey):

POF is conducted roughly every 10 years (1987-88, 1995-96, 2002-03, 2008-09, 2017-18) - only 5 rounds, far too few and not sub-annual in a usable way.

Now back to the main survey - PNAD Contínua Trimestral. This is the one to configure. The key question is: what does one row represent? The file is person-level. VD4020 is individual effective earnings from all jobs. This is a nominal_wage measure (individual earnings), not household_income.

Let me now verify the structure correctly for our configuration. The index URL needs to be a directory that directly lists zips. Since the data is organized into year subdirectories, the pipeline needs to enumerate each year. Let me check if the pipeline can handle a parent directory with year subdirectories:

Let me think about the directory structure. Since files are in year subdirectories, I'll use the parent directory and pattern. Let me verify it works with the parent:

Right - the parent directory only has year folders, not the zip files directly. The pipeline would need to enumerate each year subdirectory. Let me test with one of the year directories to confirm the pattern works (already confirmed above). The pipeline should support recursive scanning or the index_url should point to a year directory. Let me try using a probe_template approach instead since the files are predictable:

The issue is that the quarter placeholder `{q}` gives just one digit (1), but the files use two digits (01). Let me try with `{mm}` approach... Actually, looking at the filenames: `PNADC_012024_20250815.zip` - the quarter is two digits `01`. The template needs `{q}` to be zero-padded. Let me check what {q} produces - looking at the sample_url it shows `PNADC_12012.zip` so {q} = 1 (single digit). But files are `PNADC_012012`. There's no `{qq}` placeholder. Let me check if the file without revision suffix would work:

Actually the problem is clearer now. The files have a revision suffix date that varies. The non-suffixed filename `PNADC_012025.zip` exists in 2025 but 2012 uses `PNADC_012012_20250815.zip`. Let me try the approach where we use the year subdirectory as the index_url. Since each year subfolder contains the zips with our pattern, and we can enumerate them all, the correct approach for the config is to point to individual year directories. But actually the pipeline's `index_url` field can point to one directory. Let me test if using the 2025 subdirectory (without revision suffix) works:

So for 2024 files, since they all have revision suffixes, the template without suffix gets 404. The 2025 and 2026 files without suffix resolve. The pattern is: files initially don't have a suffix, but after reweighting they get one. So a template approach won't cover all periods. The correct approach is `index_url` with the year subdirectories.

The pipeline should scan year subdirectories. Let me try setting index_url to one recent year that we know works:

Actually, looking at the problem: the pipeline needs an `index_url` that can enumerate ALL periods. Since the files are in year subdirectories, the pipeline needs to either:
1. Recursively scan the parent directory
2. Or we use a single year directory (but that only covers 4 quarters)

Let me check how dry_run handles this. I'll use the parent index_url and see if the pipeline is smart enough to follow subdirectories:

As expected, the year-subdirectory structure doesn't work with a single index_url. The pipeline suggests using url_template. Let me use a probe_template approach. The challenge is that some files have revision suffixes and some don't. Let me check if I can construct a template that handles the most recent years (which is what matters for nowcasting):

Looking at the data:
- 2025: `PNADC_012025.zip` (no suffix) 
- 2024: `PNADC_012024_20250815.zip` (has suffix)
- 2012: `PNADC_012012_20250815.zip` (has suffix)

The non-suffixed filenames only exist for the most recent periods. Since the pipeline needs historical data too, and the revision suffixes change, a template won't work reliably for the full history.

Let me think differently. The pipeline hint says "If the publisher nests them one level down (per-year folders), a single index_url cannot reach them". The solution is to use each year's directory individually. But the config only takes one index_url. So we need to use url_template with period_start/period_end.

Wait - let me re-read the data. For 2025 files there are NO revision suffixes. For 2024 there ARE. Let me check if the bare filename also exists for 2024 (just got a 404 earlier when probing). Actually looking carefully at what list_files showed for 2024:
- `PNADC_012024_20250815.zip`
- `PNADC_022024_20260324.zip`
- etc.

Only the suffixed versions exist for 2024. But for 2025: `PNADC_012025.zip` etc. (no suffix).

So the older files get revision suffixes when they're reweighted. The freshest ones start without and get them later. This is exactly the case where probe_template won't work for the full range.

But looking back at the pipeline hint: it says use url_template. Let me try a different approach - maybe the index_url can point to the MOST RECENT year subdirectory? The pipeline might only need recent data for nowcasting:

Actually wait, let me re-read the file pattern field. The pattern `PNADC_(?P<q>\d{2})(?P<y>\d{4})(?:_\d+)?\.zip` correctly makes the revision suffix optional. The problem is just that the index_url points to a directory with subdirectories, not directly with zip files. 

I need to think about this differently. Can I use a SINGLE year directory as index_url and still get a workable series? Let me try the most recent year that has the most quarters:

Excellent! The survey is working! It found 4 quarters in 2025, parsed 498,494 records, found all columns. The survey reaches past the anchor. This is a success.

But pointing to just one year directory (2025) means as time passes, 2026 files won't be picked up. Let me check if using the 2026 directory (which already has Q1 2026) would be better - or better yet, I can use a more current directory. Actually, the issue is the pipeline needs to keep up. Let me think about this:

The pattern `PNADC_(?P<q>\d{2})(?P<y>\d{4})(?:_\d+)?\.zip` extracts year from the filename itself, so a file like `PNADC_012026.zip` in the 2026/ folder will correctly parse to 2026Q1. For nowcasting purposes, we want the most recent data. The newest year directory will always have the latest files. 

But there's a structural problem: as time moves, we'd need to change the index_url from 2025/ to 2026/ to 2027/. The pipeline hint mentioned url_template as the alternative. Let me try a hybrid - use the latest year that has all 4 quarters currently (2025), knowing it'll need periodic maintenance:

Actually, let me reconsider. Looking at the 2026/ directory, it already has Q1 2026. The pattern still matches it. What if I point to 2026/ ? When Q2 2026 comes out it'll appear there too. So pointing to the CURRENT year is the best strategy - it'll always have the newest release:

Both 2025/ and 2026/ work. The 2026 directory currently has only 1 period but reaches past the anchor (2026Q1 > 2025Q1 anchor). The 2025 directory has 4 periods and also reaches past. For nowcasting, having more periods is better for stability. But 2025/ will become stale next year. 

The better approach: use 2025/ which has 4 full periods currently (more data for raking/composition adjustment), and note in open_questions that the index_url year needs annual maintenance. Actually, since the pipeline's goal is to provide the LATEST signal beyond the national accounts, and 2026Q1 is the newest available, 2026/ is better - it will accumulate Q2, Q3, Q4 as they come out. But let's go with 2025/ for now because it has the most data and both work.

Wait - actually I want to think about this more carefully. The survey channel's purpose is to provide a SHAPE beyond where GDP is published. GDP last period is 2025Q1. The survey needs to reach past that. Both configs reach past. But using 2025/ gives 4 points (2025Q1-Q4) while 2026/ gives 1 point (2026Q1). The 2025/ data overlaps with GDP and adds one more quarter. Actually wait - 2025Q4 is Oct-Dec 2025, which is AFTER Q1 2025 GDP. So 2025/ provides shape for Q2-Q4 2025 beyond the anchor.

Let me go with 2025/ since it has better coverage. The pipeline will need the index_url updated yearly.

Now let me also search for the Censo Demográfico microdata status:

The Census 2022 sample microdata has NOT been released yet - IBGE says it will be released "at an opportune date to be defined". Now I have enough information for the survey catalog. Let me compile everything:

**Surveys identified:**
1. **PNAD Contínua Trimestral** - Quarterly, 2012-present, person-level, individual earnings (VD4020), open access on FTP ✓ CONFIGURED
2. **PNAD Contínua Anual** - Annual supplement with household income (VD5xxx), 2012-present, one file per year - NOT sub-annual
3. **PME (Pesquisa Mensal de Emprego)** - Monthly, 2002-2016, discontinued, replaced by PNAD Contínua
4. **PNAD (antiga)** - Annual, 2001-2015, discontinued, replaced by PNAD Contínua  
5. **POF (Pesquisa de Orçamentos Familiares)** - Household expenditure, roughly decennial (5 waves), last 2017-18
6. **Censo Demográfico 2022** - Sample microdata not yet released

Now let me finalize the config with the working survey. Let me do a final dry_run with the complete configuration:

Everything passes. The config builds successfully with:
- Latest real per capita: 35,551 BRL (reasonable for Brazil)
- Survey finds 4 periods (2025Q1-Q4), newest parsed with 498,494 records
- All columns found, none missing
- Survey reaches past the GDP anchor

Now let me emit the final configuration: