# ADR 0005: Site and health board lookup resources

## Context

Two checks were run before committing to `dim_site` and `dim_health_board`'s sources.

**Sites.** `exploration/01_natural_key_check.py` checked whether every `TreatmentLocation` code used in `ae_weekly` (32 distinct codes across the full history) appears in the PHS "Current NHS Hospitals in Scotland" lookup (CKAN package `hospital-codes`, resource `c698f450-eeed-41a0-88f7-c1e40a568acc`). All 32 were found. However, that lookup has no status or history field at all, so it cannot say whether a code is still an operating ED, nor record transitions like the one found for `G405H` in [ADR 0003](0003-duplicate-natural-key-quarantine.md).

Searching the PHS CKAN catalogue (`package_search`) for a resource with closure or history information found "NHS Scotland Accident & Emergency Sites" (package `nhs-scotland-accident-emergency-sites`, resource `1a4e3f48-3d9b-4769-80e9-3ef6d27852fe`). This resource:
- is keyed by `TreatmentLocationCode`, the same code `ae_weekly` uses (the generic hospital lookup uses a differently-named `HospitalCode` column with the same values, but isn't documented as the same code);
- has 102 rows, with a `Status` column: 61 `Open`, 41 `Closed`;
- covers every one of the 32 `TreatmentLocation` codes in `ae_weekly`;
- has a free-text `Comments` column that documents site transitions, including the exact one needed for `G405H`: *"Until 02 May 2015 08:00hrs Southern General Hospital when Queen Elizabeth University Hospital opened and Southern General Hospital closed. Re-named from Southern General University Hospital to Queen Elizabeth University Hospital on 03 July 2015."*

**Health boards.** `exploration/01_natural_key_check.py` also checked every distinct `HBT` value in `ae_weekly` (14 codes) against the "Health Board 2014 - Health Board 2019" lookup (package `geography-codes-and-labels`, resource `652ff726-e676-4a20-abda-435b98dd7bdc`), which lists 18 board codes total, 4 of them superseded (`S08000018`, `S08000021`, `S08000023`, `S08000027`, each with an `HBDateArchived`). None of the 4 superseded codes appear anywhere in `ae_weekly`, at any date. Every `HBT` value, including on 2015 rows, is already a current (2019-era, or earlier-and-never-changed) code.

## Decision

**Sites**: `dim_site` is built from the "NHS Scotland Accident & Emergency Sites" lookup, not the generic "Current NHS Hospitals in Scotland" lookup. It is a better fit on every count above, and because it already covers every code with open/closed status, the "inferred member" fallback (a placeholder `dim_site` row for an unmatched code, flagged `is_inferred` with a default name) that was proposed as a contingency is not needed for version 1. The pattern is still worth keeping in mind: if a future PHS revision introduces a `TreatmentLocation` code not yet in this lookup, an inferred member with `is_inferred = true` and a generated default name is the right fallback, so the fact-to-dimension `relationships` test fails loudly as a flagged, handled case rather than crashing a run.

**Health boards**: confirmed that `ae_weekly` itself never carries a superseded board code. PHS has already restated the entire history to current codes. This changes what the version 2 SCD Type 2 upgrade for `dim_health_board` is for: it is not needed to make `fct_ed_weekly` join correctly (the fact's `HBT` is always current), it is needed so `dim_health_board` can show its own history (for example, "this board was created in 2019 from the merger of what used to be coded `S08000021`"). `BUILD_SPEC.md`'s board-and-site-history section has been updated to reflect this.

## Alternatives considered

**Keep the generic hospital-codes lookup, and add inferred members for anything it's missing.** Rejected: the gap it would need to cover doesn't exist (zero missing codes), and the dedicated A&E sites resource is a strictly better source where it does exist: same code, has status, has history notes.

**Use both lookups, merging them.** Rejected: no information in the generic lookup isn't already in (or inferable from) the dedicated one for this project's purposes (name, board, postcode all present in both); maintaining two sources for one dimension adds ingestion surface for no benefit.

## Consequences

- `dim_site`'s source is `nhs-scotland-accident-emergency-sites` resource `1a4e3f48-3d9b-4769-80e9-3ef6d27852fe`; the generic hospital-codes lookup is not ingested.
- `dim_site` can carry a `status` (open/closed) attribute directly from the source, useful for the site drill-down dashboard page (showing a site as closed rather than silently absent).
- Version 2's SCD Type 2 work for `dim_health_board` is scoped to the board dimension's own history, confirmed independent of anything in `ae_weekly`.
- The NRS population lookup resource ID is still unconfirmed; it should get the same treatment (search, confirm coverage) before it's ingested. (Since confirmed as `27a72cc8-d6d8-430c-8b4f-3109a9ceadb1` by `exploration/02_population_check.py`, see [ADR 0007](0007-population-grain.md).)
