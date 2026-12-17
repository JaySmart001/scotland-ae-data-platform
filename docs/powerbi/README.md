# Power BI

The Power BI version of the three Metabase dashboards, built on the SQL Server marts. Power BI Desktop runs only on Windows, so it runs in a Windows 11 VM on the Mac (Parallels or VMware Fusion) and reads SQL Server across the VM network as `reporter`. The decisions behind this are in [ADR 0014](../adr/0014-powerbi-on-sqlserver-marts.md).

What's in the repository:

| Path | What it is |
|---|---|
| `powerbi/ScotlandAE.pbip` | The Power BI project. Open this in Power BI Desktop. |
| `powerbi/ScotlandAE.SemanticModel/definition/` | The whole semantic model as TMDL: tables, Power Query sources, relationships, every measure, the two parameters |
| `powerbi/ScotlandAE.SemanticModel/DAXQueries/Parity.dax` | The parity query (see [Checking the measures](#checking-the-measures)) |
| `powerbi/ScotlandAE.Report/` | Three empty pages, named after the Metabase dashboards. A project opens through its report, so this has to exist before any visuals do. |
| `docs/powerbi/parity_expected.md` | What the parity query should return, written by `make powerbi-parity` |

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
5. Open `ScotlandAE.pbip` from the shared `powerbi` folder (see [Getting the project into Windows](#getting-the-project-into-windows)). Then **Refresh**. When asked for credentials for `scotland-ae-sqlserver;scotland_ae`, choose **Database**, user `reporter`, and the `SQLSERVER_REPORTER_PASSWORD` from the Mac's `.env`. Power BI keeps it in its own credential store, never in the project files.
6. Save. Power BI Desktop adds its own files (lineage tags, diagram layout, `.pbi/` settings). Check `git status` on the Mac before committing: the data cache must not appear.

### Getting the project into Windows

Power BI Desktop saves a project in place, so Windows should open the repository's own `powerbi/` folder rather than a copy. Share only that folder, not the whole repository, so `.env` and its passwords stay on the Mac.

With VMware Fusion:

1. Install VMware Tools in Windows if it isn't already: **Virtual Machine > Install VMware Tools**, then run the installer from the mounted disc and restart.
2. With the VM selected in the Virtual Machine Library, open **Settings > Sharing** and tick **Enable Shared Folders**.
3. Click **+**, choose the repository's `powerbi` folder, and set **Permissions** to **Read & Write**.
4. In Windows, the folder is under `\\vmware-host\Shared Folders\powerbi`, and Fusion also adds a **VMware Shared Folders** shortcut. Open `\\vmware-host\Shared Folders\powerbi\ScotlandAE.pbip` from there. If Power BI won't save to a network path, map it to a drive letter first with `net use Z: "\\vmware-host\Shared Folders"` and open `Z:\powerbi\ScotlandAE.pbip`.

Fusion's shared folders may not work in a Windows on Arm VM. A VMware community answer from June 2025, about Fusion 13.6.3, said folder sharing still didn't work for Windows on Arm guests. Fusion 26.5 ships VMware Tools for Windows on Arm, but whether it includes shared folders hasn't been checked. If `\\vmware-host` doesn't appear, use git instead:

1. Install Git for Windows (it has an Arm64 build) and clone the repository in Windows, for example to `C:\src\scotland-ae-data-platform`.
2. Check out the branch being worked on, open `powerbi\ScotlandAE.pbip` from the clone, and save in Desktop as usual.
3. Commit and push from Windows (`git status` first: the data cache must not appear), then pull on the Mac.

Turning on macOS File Sharing (SMB) for Windows to map the folder would also work, but macOS File Sharing listens on every network interface, including Wi-Fi, which is what `SQLSERVER_BIND_ADDRESS` is careful to avoid.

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

Then, as `reporter`, it checks that every imported column exists in the marts with a compatible type, that the one side of every relationship is unique and every many-side value has a match, and that `dim_date`'s dates are unique, never null and have no gaps, which Power BI requires of a marked date table.

The DAX is still only parsed by Power BI itself: a misspelt function or a wrong argument shows up when the project opens.

## Page checklist

Each page mirrors a Metabase dashboard (`dashboards/*.json`), and every page carries:

- a text box with PHS's caveat: "These weekly statistics should not be used to monitor performance against the 4-hour A&E access standard, because they cover most but not all A&E activity. Figures show the share of patients seen within 4 hours."
- the note that the planned/unplanned breakdown only exists from November 2020
- a card with `Latest week ending`
- the attribution: "Contains public sector information licensed under the Open Government Licence v3.0, sourced from Public Health Scotland."

**Scotland overview** (no board filter):

- [ ] Line: `Total attendances` by `dim_date[full_date]`
- [ ] Line: `Share within 4 hours` by week
- [ ] Line: `Over 8 hours` and `Over 12 hours` by week
- [ ] Line: `Share within 4 hours` and `Rolling 13w share within 4 hours` by week

**Board comparison**:

- [ ] Bar: `Rolling 13w share, latest week` by `dim_health_board[board_name]`, sorted descending, with a text box: ranked on 13 weeks because a single week is noisy for a small board
- [ ] Table: `board_name`, `Attendances per 100,000, latest week`, sorted descending
- [ ] Card: `Population estimate caption, latest week`

**Pipeline health**:

- [ ] Table: `source`, `status`, `is_stuck_running`, `last_successful_run_at_utc`, `days_since_last_success`, with conditional formatting on `is_stuck_running` and on any status other than `succeeded`
- [ ] Card: `Sources stuck running`

Then: run the parity query, take a screenshot of each page for the README, and commit what Power BI Desktop saved.

## Not verified yet

- Opening the project in Power BI Desktop. The first attempt (Desktop 2.161.851.0, December 2026) failed with `PFE_XL_MEASURE_COLUMN_ALREADY_EXIST`, because a measure was named like a column. That's fixed, and `make powerbi-check` now covers it, but the fixed model hasn't been opened yet. The TMDL is parsed, validated and written back out with Microsoft's Tabular Object Model library (`Microsoft.AnalysisServices` 19.120.4), and the report files validate against Microsoft's published JSON schemas. The DAX itself is only parsed when Power BI loads the model.
- A connection from Windows to SQL Server. On the Mac side, Docker Desktop publishes on a VM network address: a throwaway container published on `172.16.27.1` (Fusion's NAT network, `bridge101`) answered there and refused connections on `127.0.0.1` and on the Wi-Fi address, and `make sqlserver-up`'s check accepted that address. Nothing has connected from inside the VM yet.
- Fusion shared folders in a Windows on Arm VM (see [Getting the project into Windows](#getting-the-project-into-windows)).
