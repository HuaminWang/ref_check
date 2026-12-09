---
name: ref-check
description: Audit and normalize BibTeX references, verify published versions, check conference pagination and journal metadata, correct publisher and venue names, and protect title capitalization. Use for bibliography reviews and controlled reference updates with before/after comparisons.
license: MIT
---

# ref-check

Run the bundled scripts for the user; invoking the skill requires no environment setup. Resolve scripts relative to this `SKILL.md`. The installer automatically uses the user's home directory and honors existing `AGENT_SKILLS_DIR`, `CODEX_HOME`, and `CLAUDE_CONFIG_DIR` overrides. Never hard-code a user's home, manuscript path, SSH host, or repository URL. See [README.md](README.md) for installation and usage.

## Scope and evidence

- Default to references actually cited by a fresh successful build. Use `audit --aux main.aux --fls main.fls` for BibTeX, or `--bcf main.bcf --fls main.fls` for biblatex. Follow included auxiliary files. Commented-out citations are not selected. `nocite{*}` intentionally selects everything.
- Respect explicit keys, exclusions, and requests to include unused entries. A previous exception does not change the default for the next task. `--keys` overrides citation scope; `--scope all` must be intentional.
- Compile using the project's existing tool/engine. If compilation is unavailable or fails, report that limitation. Do not silently use stale auxiliary records or change a cited-only task into an all-entry task. The script accepts one `.bib` at a time; absent keys may belong to other bibliography files.
- Start with **DBLP** to find the formally published version and its BibTeX, especially for computer-science conference and journal papers. Prefer the matching published record over a CoRR/preprint record; DBLP indexing alone does not establish peer review. Follow the record's DOI or proceedings link to verify publication status and identity. Match title, authors, identifiers, and content before replacing a preprint; an extended paper is not automatically the same citation.
- Next prefer an official accepted/online-first version, retaining only assigned metadata. Retain a preprint when no corresponding formal version can be established.
- Use the verified DBLP export as the initial citation format, retaining author spelling, proceedings parts, series, volume, pages and publisher. Keep the manuscript's citation key and apply its agreed venue-name convention. If DBLP has no suitable record or is inaccessible, use the publisher/proceedings/repository directly; use Crossref and Google Scholar for discovery and corroboration. `lookup` defaults to DBLP; `--provider crossref` explicitly selects the fallback. Neither provider's candidates prove identity or peer review. State access limitations and the source actually checked.
- When DBLP and the publisher use different years, report both and distinguish conference, online and proceedings dates. Follow the user's selected year convention; do not silently replace it with another source's year. Dataset repositories remain authoritative for dataset versions and identifiers.

## Checks

Apply the same source-verification process to **every selected record**, including familiar venues and fields that are already populated. Dictionary matches and an empty warning list do not establish correctness. The local scan produces a pending checklist for every record; the agent verifies it against official sources.

| Check | Journal article | Conference paper |
| --- | --- | --- |
| Identity and type | Same published work; normally `@article` with `journal` | Same published work and track; normally `@inproceedings` with `booktitle` |
| Publication name | Official journal name or the explicitly requested standard abbreviation | Official conference/proceedings identity, then the agreed naming convention |
| `year` | Year of the cited published version; reconcile online-first and issue dates | Follow the selected citation convention; distinguish event year from proceedings/online publication year and disclose source conflicts |
| `volume`, `number` | Verify assigned values and their meaning; do not assume all journals have numbered issues | Check all venues, including unfamiliar ones; volumes/issues may belong to a proceedings series |
| `pages` / article identifier | Verify the assigned range or article identifier and the template's supported field | Verify formal proceedings pagination or paper identifier; never infer it from PDF length |
| `publisher` | Verify if supplied or needed by the citation format; do not require it just because the entry is an article | Verify the publisher of the cited proceedings, not merely the conference brand |
| `organization` | Verify the stated organization's role; it is not another spelling of `publisher` | Verify the organizer separately; a sponsor, organizer, and publisher may differ |
| `series` | Check when supplied | Keep the series separate from the conference, its volume, and its publisher |
| Other supplied fields | Check authors, title, identifiers, dates, and other existing fields against the same version | Same; preserve the identity of parts, tracks, workshops, and joint meetings |

For each field, record one of five outcomes: `verified`, `correction_needed`, `not_assigned`, `not_applicable`, or `unresolved`. If an assigned, applicable value is absent or wrong, propose the verified value. If the publisher has not assigned it, or the field does not apply to the citation, explain the omission in the review rather than adding placeholders to BibTeX. Absence from a single export is not proof that a field is never assigned. When the official record and publication convention cannot settle it, use `unresolved`. Never fill a volume from the year, set an issue to `1` by default, or use PDF-local pages as a published range. For electronic identifiers, check how the actual bibliography style renders them.

**Names:** verify both `journal` and `booktitle` even when they are spelled out. Compare wording, spelling, case, abbreviations, and redundant additions with the official source. Do not universally add or remove words such as `Journal`, `Transactions`, `Proceedings`, or `International`. [venue_rules.json](references/venue_rules.json) supplies editable style suggestions, not an allowlist of venues to check. Unknown full journal names, abbreviations, and conference names all require verification. A full-name-plus-acronym convention for conferences does not automatically apply to journals. Preserve Findings, workshops, challenges, joint meetings, and part/volume identifiers instead of replacing them with the main-conference name.

**Roles and case:** verify publisher and organization independently; rename a field only when the official record supports that role. Do not blindly convert `organization` to `publisher` or duplicate one name into both. Protect official model/dataset/acronym spelling in titles, keeping punctuation outside the protection, e.g. `{BLIP-2}: ...`. The token dictionary is only a detection aid: inspect unfamiliar terms too. Ordinary sentence case may be intentional under the manuscript's style; do not protect entire titles or impose title case globally.

**Integrity:** review datasets, technical reports, and repository records under their own publication conventions. Keep citation keys stable and distinguish duplicate occurrences. Resolve macros, concatenations, inherited fields, and supported alternatives such as `date` or electronic article identifiers before treating them as omissions. Preserve comments, encoding, line endings, field order, and unrelated content.

`venue_source_url` documents the naming convention only. Verify each paper's own publication record before using any year, volume, or pages from that source.

## Review and application

1. Check `git status` and any user-specified history range. When summarizing an earlier revision, compare actual diffs and the conversation's confirmed preferences; distinguish historical edits from verified reusable rules.
2. Run `audit`, then verify every selected record's checklist, not only flagged entries. Run `lookup` to discover DBLP records, inspect the matching BibTeX export, and verify the linked official publication. Use `lookup --provider crossref` when supplemental discovery is needed. The commands send selected titles/DOIs to the selected service and never mark candidates verified. Record sources and field outcomes in `review.json`, then run `review` as described below. Distinguish confirmed changes, justified omissions, and unresolved checks; report access failures or partial coverage.
3. Save a JSON change plan with the `bib_sha256` from the audit. Each change uses `key`, one-based `occurrence`, `field`, exact raw `before` and `after`, and `kind`. Raw values include their BibTeX delimiters. Use `before: null` for insertion, `field: "@type"` for type changes, and `rename_to: "booktitle"` to rename a field without deleting its comments.
4. Style changes require a `reason`. Metadata changes also require `source_url` (HTTPS), `identity_verified: true`, and `publication_status`: `peer_reviewed_published`, `accepted_online`, `preprint`, or `dataset`. These are the reviewer's recorded judgments, not checks performed by the script. Record why a retained preprint or online-first version is appropriate. Do not misclassify a factual correction as style to bypass evidence.
5. Run `apply` without `--write` to show the actual proposed diff. Honor the user's current approval sequence. If edits are already authorized, apply without asking again; if review was requested first, present the concrete comparison and wait. The script does not delete entries or fields; complex removals need a separately reviewed patch.
6. After authorized edits, run `git diff --check`, show the full relevant `git diff`, rebuild with the existing engine, and inspect the logs, `.bbl`, and affected rendered references. Check the displayed names, metadata, punctuation, and spacing. Missing references, duplicate entries, and style warnings remain distinct from compilation success. A style-induced space or omitted optional field is not a reason to invent publication metadata.
7. Commit or push only within the user's authorization. Keep audit/evidence/plan files outside the manuscript repository or under an explicitly ignored directory. Never publish local reports, credentials, manuscript files, or machine paths with the skill.

If compilation is unavailable on a remote host, run the offline script check there and report compilation separately. Installation into a shared directory does not authorize editing or publishing any manuscript.

## Verification coverage

`audit.json` contains `records[].checks` for each entry, with all checks initially `unresolved`. Create `review.json` with the same `bib_sha256` and a `reviews` list. Each row identifies `key`, one-based `occurrence`, and a `checks` mapping with exactly the audit's check names. For example, one check may be:

```json
"volume": {
  "status": "verified",
  "expected": "{139}",
  "source_url": "https://proceedings.mlr.press/v139/radford21a.html",
  "reason": "The official paper record assigns PMLR volume 139."
}
```

- For `verified` and `correction_needed`, `expected` is the raw BibTeX value, including its delimiters. For `@type`, use the bare entry type. For the `publication` check, record the verified publication status (`peer_reviewed_published`, `accepted_online`, `preprint`, or `dataset`) and explain the identity/version match. A proposed field removal uses `correction_needed` with `expected: null` and a separately reviewed patch; `apply` does not delete fields.
- `not_assigned` and `not_applicable` require an official source and a reason; they cannot silently excuse an existing value that conflicts with the source. Core identity fields cannot be exempted. Every resolved check needs `source_url` and `reason`. Missing rows or checks remain unresolved, including for known venues.
- Supported equivalent fields use `via: "date"` for `year`, or `via: "eid"`, `"article-number"`, or `"articleno"` for `pages`; `expected` then refers to that field's raw value. For a macro or inherited field, record its processor-verified raw `resolved` value and compare `expected` to that value; explain the resolution in `reason`.
- `review` checks coverage, evidence annotations, and consistency with the local values. It does not authenticate source content or perform the agent's scholarly judgment. It returns an error for an incomplete review. When partial edits are authorized, report the unresolved items and apply only the approved, verified subset; do not relabel the full audit as complete.

## Agent command reference

Run these from the manuscript directory after locating the installed skill. This Unix example derives the default location automatically; if this skill was loaded elsewhere, use its actual directory. On Windows, resolve `Path.home()` and use an available Python interpreter with the same script arguments.

```bash
set -eu
skill_dir="${AGENT_SKILLS_DIR:-$HOME/.agents/skills}/ref-check"
review_dir="$(mktemp -d)"
git status --short
latexmk -pdf -recorder -interaction=nonstopmode -halt-on-error main.tex
python3 "$skill_dir/scripts/ref_check.py" audit \
  --bib refs.bib --aux main.aux --fls main.fls --out "$review_dir/audit.json"
python3 "$skill_dir/scripts/ref_check.py" lookup \
  --audit "$review_dir/audit.json" --out "$review_dir/evidence.json"
# If DBLP has no suitable record, supplement with Crossref for the selected key:
# python3 "$skill_dir/scripts/ref_check.py" lookup --provider crossref \
#   --audit "$review_dir/audit.json" --keys KEY --out "$review_dir/crossref.json"
# Verify every selected record against official sources and prepare review.json.
python3 "$skill_dir/scripts/ref_check.py" review \
  --audit "$review_dir/audit.json" --review "$review_dir/review.json"
# Present key / field / before / after / source / reason, then prepare changes.json.
python3 "$skill_dir/scripts/ref_check.py" apply \
  --bib refs.bib --plan "$review_dir/changes.json"
# Run the remaining steps when edits are authorized.
python3 "$skill_dir/scripts/ref_check.py" apply \
  --bib refs.bib --plan "$review_dir/changes.json" --write
git diff --check
git diff -- refs.bib
latexmk -pdf -recorder -interaction=nonstopmode -halt-on-error main.tex
```

Use the project's configured engine instead of `-pdf` when needed. For biblatex, replace `--aux main.aux` with `--bcf main.bcf`. `--keys KEY1 KEY2` selects specific references without citation records; `--scope all` requests an intentional full-file audit. `lookup --keys KEY1` limits online searches. Inspect `main.log` and `main.blg` after compilation. Use `python3 scripts/self_test.py` from the skill directory to check the executable workflow without a manuscript.
