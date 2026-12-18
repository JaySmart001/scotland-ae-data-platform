# Power BI

The Power BI version of the three Metabase dashboards, built on the SQL Server marts. Power BI Desktop runs only on Windows, so it runs in a Windows 11 VM on the Mac (Parallels or VMware Fusion) and reads SQL Server across the VM network as `reporter`. The decisions behind this are in [ADR 0014](../adr/0014-powerbi-on-sqlserver-marts.md).

What's in the repository:

| Path | What it is |
|---|---|
| `powerbi/ScotlandAE.pbip` | The Power BI project. Open this in Power BI Desktop. |
| `powerbi/ScotlandAE.SemanticModel/definition/` | The whole semantic model as TMDL: tables, Power Query sources, relationships, every measure, the two parameters |
| `powerbi/ScotlandAE.SemanticModel/DAXQueries/Parity.dax` | The parity query (see [Checking the measures](#checking-the-measures)) |
| `powerbi/ScotlandAE.Report/` | The three report pages, named after the Metabase dashboards and built in Power BI Desktop: a folder per page and a `visual.json` per visual |
| `docs/powerbi/parity_expected.md` | What the parity query should return, written by `make powerbi-parity` |

Desktop also saves files of its own: a lineage tag on every table, column and measure, `diagramLayout.json` for the model view, `cultures/en-GB.tmdl` (Q&A synonyms generated from the table and column names, no data), `.platform` files for Fabric's git integration, and editor settings under `.pbi/`. They're committed as Desktop writes them.

No data is committed. `.gitignore` excludes `*.pbix`, `*.pbit`, `*.abf` and the project's `.pbi/cache.abf` and `.pbi/localSettings.json`, and `tools/tests/test_powerbi.py` fails if any of those would be tracked.

## The model

Import mode. The marts are small (8,624 board-weeks and about 25,000 fact rows on the live data), and an imported model keeps working when SQL Server is stopped.

| Table | Source | Grain | Relationships |
|---|---|---|---|
| `fct_ed_weekly` | `marts.fct_ed_weekly` | site, week ending, attendance category | many-to-one to all four dimensions |
| `dim_date` | `marts.dim_date` | calendar day | marked as the date table, key `full_date` |
| `dim_site` | `marts.dim_site` | site | `site_key` |
| `dim_health_board` | `marts.dim_health_board` | current board | `board_key` |
| `dim_attendance_category` | `marts.dim_attendance_category` | category | `attendance_category_key` |
| `mart_rates` | `marts.mart_rates` | board, week ending | to `dim_health_board` and to `dim_date` on `week_ending` |
| `mart_pipeline_health` | `marts.mart_pipeline_health` | source, latest run | none |

Every relationship filters in one direction, from the dimension to the fact. The facts relate to `dim_date` on the date itself rather than on `date_key`, so the time intelligence functions in the measures work on a column of the marked date table. Automatic date/time is off, so Power BI doesn't build a hidden date table for every date column. Surrogate keys and the fact's raw count columns are hidden: visuals use the measures. Server and database are the parameters `SqlServer` (default `scotland-ae-sqlserver`) and `SqlDatabase` (default `scotland_ae`).

`mart_rates` brings in each board-week's population rather than the population table, so the rule for choosing a population year (that week's year, or the board's latest year if that one isn't published yet) stays in SQL and isn't written a second time in DAX.

## Measures

Every share is a ratio of summed counts, never an average of shares, so it's right at every level: site, board, Scotland, one week or many.

| Measure | Definition | Matches |
|---|---|---|
| `Total attendances`, `Within 4 hours`, `Over 4/8/12 hours` | `SUM` of the fact's counts | `mart_board_weekly` summed |
| `Share within 4 hours` | `DIVIDE(within, attendances)`, blank on zero | `safe_percentage` |
| `Rolling 4w attendances` / `within 4 hours` / `share` | The 28 days up to the latest week in context. Blank unless all 4 weeks have data | `mart_trends.rolling_4w_*` |
| `Rolling 13w ...` | The same over 91 days and 13 weeks | `mart_trends.rolling_13w_*` |
| `Attendances prior year`, `Share within 4 hours prior year` | `DATEADD(dim_date[full_date], -364, DAY)`: the same weekday a year earlier ([ADR 0009](../adr/0009-year-on-year-rule.md)), not `SAMEPERIODLASTYEAR` | `mart_trends` lag 52 |
| `YoY change attendances`, `YoY change share within 4 hours` | Current minus prior year, blank when there's no prior year (share change in percentage points) | `yoy_change_*` |
| `WoW change ...` | The same, 7 days back | `wow_change_*` |
| `Board rank by 13w share` | Rank among all 14 boards by 13-week rolling share, highest first, ties sharing a rank. Blank unless exactly one board is in context (see [Board ranks](#board-ranks)) | `rank()` of `mart_trends.rolling_13w_share_within_4_hours` within the week: the Metabase board comparison's ordering |
| `Board rank by weekly share` | The same, on the week's own share | `mart_trends.rank_by_share_within_4_hours` |
| `Attendances per 100,000` | Summed attendances over the summed population of the same board-weeks | `mart_rates.attendances_per_100k`, unrounded |
| `Weekly population` | The boards' summed population, for one week only. Not `Population`, because a measure can't share a name with a column, and `mart_rates` has a `population` column | |
| `Population estimate caption` | The years used, and the fallback note when a week used the latest available year | the Metabase "Population estimate" card |
| `Latest week ending` | The latest week in the model, ignoring filters | the "Latest week ending" card |
| `... , latest week` | The rolling share, rank, rate and caption at the latest week, whatever the page's date filter | the board comparison page |
| `Sources stuck running` | Count of `is_stuck_running` | the pipeline health table |
| `Status colour` | `#1B7F3B` (green) for `succeeded` and `skipped` (a healthy run that found the file unchanged, [ADR 0012](../adr/0012-change-check-watermark-in-audit.md)), `#C62828` (red) for `failed`, `#D98200` (amber) for `running` or anything else. Blank unless one status is in context. In the `Formatting` folder | for conditional formatting (see [Colouring the pipeline health table](#colouring-the-pipeline-health-table)) |
| `Stuck running colour` | `#C62828` when `is_stuck_running` is true, blank otherwise. In the `Formatting` folder | the same |

For Scotland, no board is in context, so the rolling windows and year-on-year comparisons sum every board, and the rate divides by the boards' summed population for that week. Across several weeks, `Attendances per 100,000` is the average weekly rate, since each week's population is counted once per week.

### Board ranks

Both ranks follow `mart_trends`, so a rank in Power BI is the rank the warehouse publishes.

- **Among all 14 boards, always.** They rank over `ALL(dim_health_board)`, not `ALLSELECTED`. `mart_trends` ranks every board in each week, whatever a report shows. With `ALLSELECTED`, a slicer picking three boards would rank them 1 to 3, and Power BI would disagree with the warehouse. The cost is that a filtered page can show ranks like 4, 9 and 12. That's intended: it's each board's place in Scotland. Filters on other tables, such as a site or attendance category slicer, still change the shares being ranked.
- **On the share as the marts publish it.** The marts round shares to one decimal place, and `rank()` sees ties there: in the week ending 6 December 2026, NHS Borders and NHS Lothian are both 56.6% and both 7th. The measures compare the share in tenths of a percent (`ROUND(DIVIDE(within * 1000, attendances), 0)`), rounding halves up as SQL's `round()` does, so the same boards tie. Computing it from integers keeps an exact half from being rounded the wrong way in floating point.
- **Blank unless exactly one board is in context** (`HASONEVALUE(dim_health_board[board_key])`). A total row, Scotland, or a card with no board selected shows no rank rather than 1. A card filtered to one board shows that board's rank.

An earlier version ranked over `ALLSELECTED(dim_health_board[board_name])` and checked `ISINSCOPE(board_name)`. In the parity query, which groups by `board_code` as well, every board came out 1st: clearing the filter on `board_name` left the one on `board_code`, so each board was ranked against itself. `ALL` over the whole table clears every board column.

## Connecting from the VM

SQL Server is published on `127.0.0.1` only by default, which a VM can't reach: its traffic arrives on the hypervisor's network interface, not on loopback. `SQLSERVER_BIND_ADDRESS` in `.env` publishes it on the Mac's address on the VM network instead. `make sqlserver-up` checks the address first and refuses `0.0.0.0`, `::`, anything not a private IPv4 address, and any address that isn't on a VM network interface (`bridge100` and up, `vmnet*`, `vnic*`). The Mac's Wi-Fi address on `en0` is refused, because the rest of the local network can reach it.

While this is on, the Mac's own tools reach SQL Server on that address rather than `localhost`. dbt, the copy and the checks are unaffected, because they connect over Docker's network as `sqlserver:1433`.

### On the Mac

1. Start the VM, so its network interface exists.
2. Find the Mac's address on the VM network:

   ```sh
   ifconfig | grep -A2 -E '^(bridge1[0-9]{2}|vmnet[0-9]+|vnic[0-9]+):' | grep -E '^[a-z]|inet '
   ```

   Pick the interface whose subnet matches the VM's own address (`ipconfig` in Windows). With Parallels' shared network that's typically `10.211.55.2` on `bridge100`, but read it rather than assume it.

   With VMware Fusion, a VM on NAT ("Share with my Mac") is on Fusion's `vmnet8` network, which macOS shows as one of the `bridge10x` interfaces, not as `vmnet8`. Fusion's subnets are in its networking file:

   ```sh
   grep -E 'VNET_(1|8)_HOSTONLY_SUBNET' "/Library/Preferences/VMware Fusion/networking"
   ```

   `VNET_8` is NAT and `VNET_1` is host-only. The Mac's address is the `inet` on the `bridge10x` interface in the `VNET_8` subnet, ending in `.1`. On the Mac this was written on, NAT was `172.16.27.0` and the Mac was `172.16.27.1` on `bridge101`, while `bridge100` carried host-only. Windows' default gateway on that network is Fusion's NAT device, not the Mac, so don't use the gateway address.
3. In `.env`, set `SQLSERVER_BIND_ADDRESS=<that address>`, then run `make sqlserver` (or `make sqlserver-up` if SQL Server already has data).
4. Check where it's listening:

   ```sh
   docker port scotland-ae-data-platform-sqlserver-1      # 1433/tcp -> <address>:1433
   lsof -nP -iTCP:1433 -sTCP:LISTEN                         # only <address>:1433, no 127.0.0.1 or *
   ```

   macOS may ask whether Docker can accept incoming connections. Allow it, or the VM's connection is dropped.

### In Windows

1. Install every Windows update first. On Windows on ARM, Power BI Desktop needs the September 2025 cumulative update (KB5065789) or later. Then install Power BI Desktop from the Microsoft Store.
2. Map a name to the Mac's address. In Notepad run as administrator, add this line to `C:\Windows\System32\drivers\etc\hosts`:

   ```
   <address>    scotland-ae-sqlserver
   ```

   The model's `SqlServer` parameter uses this name, so no IP address goes into the project.
3. In PowerShell:

   ```powershell
   Test-NetConnection scotland-ae-sqlserver -Port 1433     # TcpTestSucceeded : True
   ```

4. Trust the container's self-signed certificate for this server only. Power BI encrypts SQL Server connections and checks the certificate, and the local container's certificate is self-signed. Set a user environment variable, then restart Power BI Desktop:

   ```powershell
   [Environment]::SetEnvironmentVariable("PBI_SQL_TRUSTED_SERVERS", "scotland-ae-sqlserver", "User")
   ```

   The connection stays encrypted, but Power BI no longer verifies the server, the same trade-off as `TrustServerCertificate=yes` in [ADR 0013](../adr/0013-sqlserver-second-dbt-target.md). It's acceptable for a container on the same Mac and wrong for a production server. Don't use Power BI's "connect without encryption" fallback instead.
5. Open `powerbi\ScotlandAE.pbip` from the Windows clone (see [Getting the project into Windows](#getting-the-project-into-windows)). Then **Refresh**. When asked for credentials for `scotland-ae-sqlserver;scotland_ae`, choose **Database**, user `reporter`, and the `SQLSERVER_REPORTER_PASSWORD` from the Mac's `.env`. Power BI keeps it in its own credential store, never in the project files.
6. Save. Power BI Desktop adds its own files (lineage tags, diagram layout, `.pbi/` settings). Check `git status` in the clone before committing: the data cache must not appear (see [Committing from Windows](#committing-from-windows)).

### Getting the project into Windows

Power BI Desktop saves a project in place, so the obvious route would be a Fusion shared folder over the repository's `powerbi/` folder. Shared folders weren't available in the Windows 11 on Arm VM this was built with (Fusion 26.5), as a VMware community answer from June 2025 had said of Fusion 13.6.3. So Windows works on its own clone of the repository and pushes from there.

1. Install Git for Windows (it has an Arm64 build). It includes Git Credential Manager.
2. In PowerShell:

   ```powershell
   git clone https://github.com/JaySmart001/scotland-ae-data-platform.git C:\src\scotland-ae-data-platform
   cd C:\src\scotland-ae-data-platform
   git switch <branch>
   ```

3. Open `C:\src\scotland-ae-data-platform\powerbi\ScotlandAE.pbip` in Power BI Desktop.

The clone has no `.env`, and doesn't need one: Power BI only needs `reporter`'s password, which it keeps in its own credential store.

Turning on macOS File Sharing (SMB) for Windows to map the Mac's folder would avoid a second clone, but macOS File Sharing listens on every network interface, including Wi-Fi, which is what `SQLSERVER_BIND_ADDRESS` is careful to avoid.

### Committing from Windows

Set the commit identity once in the clone, to the same name and GitHub noreply address used on the Mac (`git config user.name` and `git config user.email` there show them):

```powershell
git config user.name "<name>"
git config user.email "<id+name>@users.noreply.github.com"
```

After saving in Power BI Desktop, look before staging anything:

```powershell
git status --short --untracked-files=all
git diff --stat
```

Nothing ending in `.abf`, `.pbix` or `.pbit` and no `localSettings.json` should be listed. `.gitignore` excludes them, so if one appears, the ignore rules have been bypassed and it mustn't be committed. Then stage only the project folder, commit and push:

```powershell
git add powerbi
git status --short
git commit -m "<message>"
git push -u origin <branch>
```

The first push opens Git Credential Manager's GitHub sign-in in a browser, and later pushes reuse it. Then `git pull` on the Mac and run `make powerbi-check`, which reads whatever Desktop wrote.

`.gitattributes` stores everything under `powerbi/` with LF line endings, so a save from Windows diffs only what changed, whatever `core.autocrlf` is set to. `tools/tests/test_powerbi.py` checks the attribute applies.

### Switching it off

1. Set `SQLSERVER_BIND_ADDRESS=127.0.0.1` in `.env` (or delete the line), then run `make sqlserver-up`. Compose recreates the container with the loopback binding, and the data volume is kept.
2. `docker port scotland-ae-data-platform-sqlserver-1` shows `127.0.0.1:1433` again, and `Test-NetConnection` from the VM returns `False`. The imported model still opens in Power BI. Only refreshes fail.

## Checking the measures

DAX runs only inside Power BI, so the measures are checked the way the SQL Server build was: compute the same numbers independently and compare.

1. Refresh the model in Power BI.
2. On the Mac, against the same SQL Server data: `make powerbi-parity`. This rewrites `docs/powerbi/parity_expected.md` and `powerbi/ScotlandAE.SemanticModel/DAXQueries/Parity.dax`. The expected values cover NHS Ayrshire and Arran, NHS Borders and Scotland in seven weeks:
   - the first week, before any window is full
   - the 4th and 13th weeks, the first with each rolling window
   - the 52nd and 53rd weeks, the last without a prior year and the first with one
   - the week ending 3 January 2021, in ISO year 2020's 53rd week
   - the latest week

   Before writing anything, it compares its date-window sums, prior-year values and both board ranks with `mart_trends` for every board-week, and fails if they differ. Scotland's ranks are expected to be blank.
3. In Power BI's DAX query view, open the `Parity` tab, or paste the `.dax` file into a new tab if the tab doesn't appear, and run it. Its two result tables (boards, then Scotland) should equal the markdown table to 4 decimal places. A difference means a measure is wrong.

`make powerbi-check`, run in CI, checks the model against rules Power BI Desktop enforces when it opens a project, which Microsoft's Tabular Object Model library doesn't. The library parses, validates and writes back a model with a measure named like a column without complaint, and Desktop then refuses to open it. Without a database, the check confirms that:

- table names, column names within a table and measure names across the model are unique, ignoring case, and no measure shares a name with any column
- every relationship joins existing columns of the same type, with at most one active relationship between two tables and no two active filter paths between any pair of tables
- exactly one table is marked as the date table, with one `dateTime` key column
- every `table[column]` and `[measure]` in the measures and in `Parity.dax` exists, brackets balance, and no measures refer to each other in a cycle
- each partition's query returns exactly the model's columns, and `model.tmdl` lists every table and query
- no `VAR` uses a name Desktop is known to reject, ignoring case. So far that's `Status`, which Desktop reported as "The syntax for 'Status' is incorrect" in both tables it was tried in. It appears to be a reserved word, which hasn't been confirmed from Microsoft's documentation
- every measure in the `Formatting` folder returns at least one colour, every colour is `#RRGGBB`, and every other string it uses is a value the column it tests can hold. Power BI ignores a colour it can't read without an error, and a misspelt `"succeded"` would paint every healthy source amber. The pipeline's statuses are listed in the check, and a test fails if they stop matching the ones `ingestion/ae_pipeline/audit.py` writes.

Then, as `reporter`, it checks that every imported column exists in the marts with a compatible type, that the one side of every relationship is unique and every many-side value has a match, and that `dim_date`'s dates are unique, never null and have no gaps, which Power BI requires of a marked date table.

None of this parses DAX. A misspelt function, a wrong argument or any other syntax error only shows up when Desktop loads the model, so a new or changed measure counts as proven only once the project has been opened in Desktop with it (see [Not verified yet](#not-verified-yet)).

## Page checklist

Each page mirrors a Metabase dashboard (`dashboards/*.json`), and every page carries:

- a text box with PHS's caveat: "These weekly statistics should not be used to monitor performance against the 4-hour A&E access standard, because they cover most but not all A&E activity. Figures show the share of patients seen within 4 hours."
- the note that the planned/unplanned breakdown only exists from November 2020
- a card with `Latest week ending`
- the attribution: "Contains public sector information licensed under the Open Government Licence v3.0, sourced from Public Health Scotland."

**Scotland overview** (no board filter):

- [x] Line: `Total attendances` by `dim_date[full_date]`
- [x] Line: `Share within 4 hours` by week
- [x] Line: `Over 8 hours` and `Over 12 hours` by week
- [x] Line: `Share within 4 hours` and `Rolling 13w share within 4 hours` by week

**Board comparison**:

- [x] Bar: `Rolling 13w share, latest week` by `dim_health_board[board_name]`, sorted descending, with a text box: ranked on 13 weeks because a single week is noisy for a small board
- [x] Table: `board_name`, `Attendances per 100,000, latest week`, sorted descending
- [x] Card: `Population estimate caption, latest week`

**Pipeline health**:

- [x] Table: `source`, `status`, `is_stuck_running`, `last_successful_run_at_utc`, `days_since_last_success`, with `status` coloured by `Status colour` and `is_stuck_running` by `Stuck running colour`
- [x] Card: `Sources stuck running`

### Colouring the pipeline health table

In Desktop 2.161.851.0, conditional formatting rules on the text `status` column offered only numeric conditions, so the colours come from two measures instead, applied with **Format style: Field value**. For each of the two columns:

1. Select the table visual. In the **Visualizations** pane's **Build** view, under **Columns**, open the drop-down arrow on the field (`status`, or `is_stuck_running`) and choose **Conditional formatting > Background color**.
2. Set **Format style** to **Field value**.
3. Under **What field should we base this on?**, open **mart_pipeline_health > Formatting** and choose `Status colour` (for `status`) or `Stuck running colour` (for `is_stuck_running`).
4. Leave **Apply to** on **Values only**, and choose **OK**.

For coloured text instead of a coloured cell, choose **Font color** in step 1. With a background colour, a cell the measure leaves blank (a healthy `is_stuck_running`, or the total row) keeps the default background.

Field value only offers measures that return text, and a measure Desktop can't parse has no type at all, so it's greyed out with "This field can't be used here because a matching data type is required". That's what happened to the first `Status colour`: its variable was named `Status`, and Desktop reported "The syntax for 'Status' is incorrect" when the measure was opened in the formula bar. Renaming the variable to `_status` fixed it. In DAX query view, `VAR Status = 1 RETURN Status` failed the same way in `mart_pipeline_health` and in `fct_ed_weekly`, which has no `status` column, while `_status` returned 1, and so did a variable named `is_stuck_running`, a column of `mart_pipeline_health`. So the word itself is rejected, not a clash with the column. It appears to be reserved. `make powerbi-check` fails on it.

New variables start with an underscore (`_status`), which keeps them clear of reserved words and of column and measure names. Older measures keep their names (`LastWeek`, `Window` and so on): they've been proven in Desktop, and renaming them would need proving again.

On the data this was built on, all four sources had succeeded, so only the green colour shows. The red and amber colours appear when a run fails or is still running.

Then: run the parity query, take a screenshot of each page for the README, and commit what Power BI Desktop saved.

## Checked in the VM

On 2026-12-18, with VMware Fusion 26.5 and Windows 11 on Arm on NAT:

- On the Mac, with `SQLSERVER_BIND_ADDRESS=172.16.27.1`, `docker port` showed `1433/tcp -> 172.16.27.1:1433`, `lsof` showed SQL Server listening on `172.16.27.1:1433` only, and connections to `127.0.0.1:1433` and to the Wi-Fi address were refused.
- Power BI Desktop 2.161.851.0 opened the project, after the measure name clash described in [Measures](#measures) was fixed, and refreshed every table from SQL Server across the VM network as `reporter`.
- Both result sets of the parity query matched `parity_expected.md`: all 189 values, including both board ranks and the blank ranks on Scotland's rows. The first run had every board ranked 1st, which is described in [Board ranks](#board-ranks).
- From Windows (`172.16.27.128`), `Test-NetConnection scotland-ae-sqlserver -Port 1433` reached `172.16.27.1` with `TcpTestSucceeded : True`.
- Switched off (`SQLSERVER_BIND_ADDRESS=127.0.0.1`, `make sqlserver-up`), `docker port` showed `1433/tcp -> 127.0.0.1:1433`, and from Windows the TCP connection to `172.16.27.1:1433` failed (`TcpTestSucceeded : False`) while ping still succeeded: the VM network stays up, and only SQL Server is unreachable.
- Fusion shared folders weren't available, so the project is worked on from a clone in Windows.

## Not verified yet

- The DAX syntax of any measure that hasn't been opened in Desktop. `make powerbi-check` checks names, references, relationships and the formatting measures' values, and the TMDL is parsed, validated and written back out with Microsoft's Tabular Object Model library (`Microsoft.AnalysisServices` 19.120.4), but neither parses DAX. Both passed a `Status colour` that Desktop couldn't parse. A new or changed measure is proven only when Desktop has loaded it without an error, and, if it's in the parity query, the query matches.
- The visuals against a schema. Desktop 2.161.851.0 saves `visual.json` files against version 2.16.0 of the visual container schema and `report.json` against 3.5.0, and neither version is in Microsoft's `json-schemas` repository yet. The pages, page list and version file validate against their published schemas.
