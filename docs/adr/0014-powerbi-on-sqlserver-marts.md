# 0014: Power BI reads the SQL Server marts as reporter, from a Windows VM

## Status

Accepted. The model was written in the repository first, and the three report pages were then built in Power BI Desktop and committed as PBIR.

## Context

Metabase covers the dashboards, but NHS Scotland boards report in Power BI, and the README's production translation table only claimed that Metabase "would map to" it. Power BI Desktop runs only on Windows, and this project is developed on an Apple Silicon Mac, so Desktop has to run in a Windows 11 VM.

Checked before deciding:

- Power BI Desktop supports Windows on ARM once the September 2025 cumulative update (KB5065789) is installed (Microsoft's requirements page, updated 2026-11-27).
- Power BI projects (PBIP) are documented without a preview label (updated 2026-11-23). A project stores the semantic model as TMDL text and the report as PBIR JSON. Microsoft's own `.gitignore` for a project excludes `.pbi/cache.abf`, which holds the imported data, and `.pbi/localSettings.json`.
- Power BI encrypts SQL Server connections and validates the certificate. For a server whose certificate it can't validate, Microsoft documents the `PBI_SQL_TRUSTED_SERVERS` environment variable.

## Decision

**Source: the SQL Server marts, not Postgres.** The dbt layer is already proven on SQL Server ([ADR 0013](0013-sqlserver-second-dbt-target.md)), and SQL Server is what Power BI reads in an NHS board. Reading the marts there is the realistic pairing.

**Login: `reporter`.** It has `SELECT` on `marts` and nothing else. `tools/sqlserver_reporter_check.py` proves that on the live database, and runs at the end of `make sqlserver` and in CI. As `transformer` it lists every table and view, then as `reporter` it tries each one. It fails if `reporter` can read anything outside `marts`, can't read something inside it, can create or delete, or if `marts` contains a view. A view would be a problem because every schema is owned by `dbo`, so a view in `marts` over `raw` would let `reporter` read `raw` through ownership chaining. With the grants widened on purpose (`SELECT` on `raw`, `DELETE` on `marts`, a view in `marts` over `raw`), it reported all three.

**Network: loopback by default, a VM network by opt-in.** SQL Server stays on `127.0.0.1:1433` unless `.env` sets `SQLSERVER_BIND_ADDRESS`. The VM's traffic reaches the Mac on the hypervisor's interface (`bridge100` and up for Parallels and VMware Fusion through macOS's vmnet, or `vmnet*` and `vnic*`), not on loopback, so the opt-in publishes the port on the Mac's address on that interface instead. `make sqlserver-up` runs `infra/sqlserver/check_bind_address.sh` first. The script refuses `0.0.0.0` and `::`, any address that isn't private IPv4, any address not currently assigned to this machine, and any address on an interface that isn't a VM network. The last rule matters because the Mac's Wi-Fi address is private too, and binding there would expose SQL Server to the local network.

The trade-off of the opt-in: anything in the VM can reach port 1433, and so can the `sa`, `loader` and `transformer` logins, not only `reporter`. They're protected by their random passwords, and only `reporter`'s password goes into the VM. Nothing outside the Mac and its VMs can reach the port. While it's on, the Mac's own tools reach SQL Server on that address rather than `localhost`. dbt, the copy and the checks connect over Docker's network and are unaffected. Switching back is `SQLSERVER_BIND_ADDRESS=127.0.0.1` and `make sqlserver-up`.

With VMware Fusion on NAT, the VM's network is Fusion's `vmnet8`, which macOS shows as a `bridge10x` interface, so the same rule covers it. On the Mac this was built on, a throwaway container published on Fusion's NAT address (`172.16.27.1` on `bridge101`) answered there and refused connections on `127.0.0.1` and on the Wi-Fi address.

**Project files: a clone in Windows.** Power BI Desktop saves a project in place, so the first plan was a Fusion shared folder over the repository's `powerbi/` folder only, keeping `.env` on the Mac. Shared folders weren't available in the Windows 11 on Arm VM (Fusion 26.5), so Windows has its own clone, without a `.env`, and commits and pushes from there. `.gitattributes` stores everything under `powerbi/` with LF line endings, so a save from Windows diffs only what changed whatever the clone's `core.autocrlf` setting.

In Windows, a hosts-file entry maps `scotland-ae-sqlserver` to that address, and the model's server parameter uses the name, so no IP address is committed.

**Certificate: `PBI_SQL_TRUSTED_SERVERS=scotland-ae-sqlserver`.** It's the same trade-off as `TrustServerCertificate=yes` in ADR 0013: still encrypted, but the server isn't verified. That's acceptable for a container on the same Mac. A production server presents a certificate from a trusted authority and needs neither. Power BI's fallback of connecting without encryption isn't used.

**Model: written as TMDL in the repository, Import mode.** The whole semantic model is text in `powerbi/ScotlandAE.SemanticModel/definition/`: seven tables, six relationships, the measures, and the two parameters. So the model can be reviewed in a diff, and the VM is only needed to refresh it and draw the visuals. It's a star schema (`fct_ed_weekly` and four dimensions) plus `mart_rates` for populations and `mart_pipeline_health`, rather than the pre-aggregated `mart_trends`, so the measures do the arithmetic and any slice of boards, sites or categories adds up. Import rather than DirectQuery, because the marts are small (8,624 board-weeks) and an imported model keeps working when SQL Server is stopped.

`dim_date` is marked as the date table and automatic date/time is off. The facts relate to it on the date (`week_ending` to `full_date`) rather than on `date_key`, so `DATESINPERIOD` and `DATEADD` work on the marked date column and clear any other date filters, as Power BI does for a marked date table. Surrogate keys and raw count columns are hidden. The population-year rule stays in SQL: the model imports each board-week's population from `mart_rates` rather than re-implementing the fallback in DAX.

**Measures mirror the marts.**

- Shares are always summed within-4-hours over summed attendances, never averaged.
- Rolling windows are the 28 or 91 days up to the latest week in context, blank unless 4 or 13 weeks have data. `mart_trends` is null until its window is full.
- The prior year is 364 days back ([ADR 0009](0009-year-on-year-rule.md)), not `SAMEPERIODLASTYEAR`, which would compare different weekdays.
- Attendances per 100,000 is summed attendances over the summed population of the same board-weeks, which gives each board's own rate and Scotland's rate from the same measure.
- Board ranks are among all 14 boards (`ALL(dim_health_board)`), as `mart_trends` ranks them, so a board slicer never re-ranks and Power BI never disagrees with the warehouse. `ALLSELECTED`, which would re-rank within a filter, was rejected for that reason. They rank the share in tenths of a percent, the precision the marts publish, so ties fall where `rank()` puts them, and they're blank unless exactly one board is in context, so a total or Scotland shows no rank. `Board rank by weekly share` is `mart_trends.rank_by_share_within_4_hours`; `Board rank by 13w share` orders boards as the Metabase board comparison does.

**Checks, since nothing in CI can run DAX.**

- `make powerbi-check` (`tools/powerbi_model_check.py`) reads the TMDL as text. First it checks rules Power BI Desktop enforces on opening a project and the Tabular Object Model library doesn't: unique names (ignoring case, and no measure named like any column), relationships between existing columns of one type with no ambiguous filter paths, one date table with a date key, DAX references that resolve, no measure cycles, and partitions that return exactly the model's columns, and no `VAR` named with a word Desktop rejects, such as `Status`. Measures in the `Formatting` folder, which colour the pipeline health table through field-value conditional formatting, must return `#RRGGBB` colours and test only values their column can hold, such as the statuses `audit.py` writes. Then, as `reporter`, it confirms every imported column exists in the marts with a compatible type, every column on the one side of a relationship is unique, every many-side value has a match, and the date table's dates are unique, non-null and contiguous. It caught a renamed source column and a wrong type when both were introduced on purpose, and a date deleted from `dim_date`.

  The first version only checked columns against the marts. Desktop then refused to open the model: a measure named `Population` clashed with the `population` column in `mart_rates`. The library's `Model.Validate()` reported no errors on that model, so these rules can't be left to it. The measures are now `Weekly population` and `Total attendances` (the latter clashed with `mart_rates[attendances]`).
- `make powerbi-parity` (`tools/powerbi_parity.py`) recomputes, in Python with the DAX's date-window definitions, what the measures should return for two boards and Scotland in seven edge-case weeks, and writes the DAX query that should reproduce them. It first compares its windows and both ranks with `mart_trends` on every board-week and fails on any difference. On the live data they agree on all 8,624 board-weeks. The query groups boards by code and name and filters to the two parity boards as a slicer would, so it fails if a rank clears only one board column or re-ranks within a filter. Its first run in Power BI caught exactly that: every board ranked 1st.

Both run in CI after `make sqlserver`.

**Report: a PBIR placeholder.** A `.pbip` file opens through a report, so `powerbi/ScotlandAE.Report/` holds the minimum PBIR needs: three empty pages named after the Metabase dashboards. The visuals were added in Desktop, in a clone in the Windows VM, and committed from there.

**No data in git.** `.gitignore` excludes `*.pbix`, `*.pbit`, `*.abf`, `.pbi/cache.abf` and `.pbi/localSettings.json`, and a test fails if any of them would be tracked.

## Alternatives considered

**Power BI against Postgres.** Power BI has a PostgreSQL connector, and Postgres is the system of record. It would skip the SQL Server copy, but it pairs Power BI with a database NHS boards don't run it against, and on Windows on ARM it needs the Npgsql provider set up separately.

**DirectQuery.** Always current, with no refresh. But every visual becomes a query across the VM network to an emulated x86-64 SQL Server, and the data is small enough that Import loses nothing.

**Binding to `0.0.0.0`.** The simplest way for the VM to connect. Rejected because it also publishes SQL Server to the local network, protected only by passwords.

**A second, VM-only port alongside loopback.** It would keep `localhost` working on the Mac while the VM is connected, but it needs a Compose override file and a second variable. Since every tool that matters connects over Docker's network, it wasn't worth it.

**Sharing the repository with macOS File Sharing (SMB).** Windows could map the folder with no hypervisor support, but macOS File Sharing listens on every interface, including Wi-Fi, which is the exposure the bind-address check exists to prevent.

**A Fusion shared folder.** Saves would land straight in the Mac's repository, with no second clone. Sharing only `powerbi/` would have kept `.env` out of the VM. Not available in a Windows on Arm guest.

**Building the model by clicking in Desktop, then committing what it saves.** It would avoid hand-writing TMDL, but the model couldn't be reviewed before it existed, and its measures would have no written specification to check against.

## Consequences

- Power BI Desktop has to be installed in a Windows VM, and the binding has to be switched on while it refreshes.
- The TMDL is checked by Microsoft's Tabular Object Model library (parsed and written back out) and the report JSON against Microsoft's published schemas where the version Desktop writes is published (the visuals' isn't yet), but only Power BI Desktop parses the DAX. A typo in a measure shows up when the project is first opened, and the parity query is what proves the measures are right.
- When Desktop saves, it adds lineage tags, a diagram layout, `.pbi` settings, `.platform` files and a culture file of Q&A synonyms, and rewrites some files in its own layout (one measure folded onto one line, `$schema` lines dropped from `definition.pbir` and `definition.pbism`). The first save, merged with the colour measures written by hand, changed nothing `make powerbi-check` or the parity query depends on.
- A mart column renamed or retyped in dbt fails CI through `make powerbi-check`, rather than failing the next refresh in the VM.
- `docs/powerbi/parity_expected.md` is a dated snapshot. It's regenerated against whatever data Power BI last refreshed from.
