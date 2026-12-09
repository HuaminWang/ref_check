#!/usr/bin/env python3
"""Read-only BibTeX audits, metadata candidates, and explicit reviewed patches."""
import argparse
import collections
import dataclasses
import difflib
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

RULES = Path(__file__).resolve().parents[1] / "references" / "venue_rules.json"
COMMON_CHECKS = ("publication", "@type", "title", "author", "year", "doi", "url")
TYPE_CHECKS = {
    "article": ("journal", "volume", "number", "pages", "publisher", "organization"),
    "inproceedings": ("booktitle", "volume", "number", "pages", "series", "publisher", "organization"),
}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def read_text(path):
    return Path(path).read_bytes().decode("utf-8")


def write_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def space(text, pos):
    while pos < len(text):
        if text[pos].isspace():
            pos += 1
        elif text[pos] == "%":
            end = text.find("\n", pos)
            pos = len(text) if end < 0 else end + 1
        else:
            break
    return pos


def group_end(text, start):
    """Scan one braced or quoted value, preserving nested TeX groups."""
    quote = text[start] == '"'
    depth = 0 if quote else 1
    pos = start + 1
    while pos < len(text):
        char = text[pos]
        if char == "\\":
            pos += 2
            continue
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth < 0:
                raise ValueError("Unbalanced brace in quoted value")
            if not quote and depth == 0:
                return pos + 1
        elif quote and char == '"' and depth == 0:
            return pos + 1
        pos += 1
    raise ValueError("Unclosed BibTeX value")


def value_end(text, pos):
    while True:
        if pos >= len(text):
            raise ValueError("Missing field value")
        if text[pos] in '{"':
            end = group_end(text, pos)
        else:
            token = re.match(r"[^\s,#{}()\"%]+", text[pos:])
            if not token:
                raise ValueError("Invalid bare field value")
            end = pos + token.end()
        next_pos = space(text, end)
        if next_pos < len(text) and text[next_pos] == "#":
            pos = space(text, next_pos + 1)
        else:
            return end


def literal(raw):
    """Return a single literal; leave macros/concatenations unresolved."""
    raw = raw.strip()
    if raw and raw[0] in '{"' and group_end(raw, 0) == len(raw):
        return raw[1:-1]
    return raw if re.fullmatch(r"\d+", raw) else None


def plain(value):
    return re.sub(r"[{}]", "", value or "")


@dataclasses.dataclass
class Field:
    name_start: int
    name_end: int
    start: int
    end: int
    comma: int | None


@dataclasses.dataclass
class Entry:
    key: str
    kind: str
    occurrence: int
    line: int
    type_start: int
    type_end: int
    close: int
    fields: dict


def parse(text):
    entries, counts = [], collections.Counter()
    pos = 0
    while pos < len(text):
        pos = space(text, pos)
        if pos >= len(text):
            break
        head = re.match(r"@([A-Za-z]+)\s*([{(])", text[pos:])
        if not head:
            pos += 1
            continue
        start = pos
        kind = head[1].lower()
        closing = "}" if head[2] == "{" else ")"
        pos += head.end()
        if kind in {"comment", "preamble", "string"}:
            # These records are preserved, not evaluated or changed.
            depth = 1
            while pos < len(text) and depth:
                char = text[pos]
                if char == "\\":
                    pos += 2
                    continue
                if char in '{"':
                    pos = group_end(text, pos)
                    continue
                if char == closing:
                    depth -= 1
                pos += 1
            if depth:
                raise ValueError("Unclosed special BibTeX record")
            continue
        key_end = text.find(",", pos)
        if key_end < 0 or closing in text[pos:key_end]:
            raise ValueError("Missing citation-key separator")
        key = text[pos:key_end].strip()
        if not key or re.search(r"\s|[{}]", key):
            raise ValueError("Invalid citation key")
        pos, fields = key_end + 1, {}
        while True:
            pos = space(text, pos)
            if pos >= len(text):
                raise ValueError(f"Unclosed entry: {key}")
            if text[pos] == closing:
                break
            name = re.match(r"([A-Za-z][A-Za-z0-9_:-]*)\s*=", text[pos:])
            if not name:
                raise ValueError(f"Invalid field in {key}, line {text.count(chr(10), 0, pos) + 1}")
            field_name = name[1].lower()
            if field_name in fields:
                raise ValueError(f"Duplicate field {field_name} in {key}; review manually")
            name_start, name_end = pos, pos + len(name[1])
            value_start = space(text, pos + name.end())
            end = value_end(text, value_start)
            pos = space(text, end)
            comma = pos if pos < len(text) and text[pos] == "," else None
            fields[field_name] = Field(name_start, name_end, value_start, end, comma)
            if comma is not None:
                pos += 1
            elif pos >= len(text) or text[pos] != closing:
                raise ValueError(f"Missing comma after {field_name} in {key}")
        counts[key] += 1
        entries.append(Entry(key, kind, counts[key], text.count("\n", 0, start) + 1,
                             start + 1, start + 1 + len(head[1]), pos, fields))
        pos += 1
    return entries


def without_comments(text):
    return re.sub(r"(?m)(?<!\\)%.*$", "", text)


def citation_keys(path, seen=None):
    path = Path(path).resolve()
    seen = set() if seen is None else seen
    if path in seen:
        return set(), []
    seen.add(path)
    if path.suffix == ".bcf":
        root = ET.fromstring(read_text(path))
        return {node.text.strip() for node in root.iter()
                if node.tag.split("}")[-1] == "citekey" and node.text}, [path]
    text = without_comments(read_text(path))
    keys = {key.strip() for match in re.findall(r"\\citation\{([^}]*)\}", text)
            for key in match.split(",") if key.strip()}
    paths = [path]
    for child in re.findall(r"\\@input\{([^}]+)\}", text):
        more, files = citation_keys(path.parent / child, seen)
        keys.update(more)
        paths.extend(files)
    return keys, paths


def check_freshness(fls, records, bib):
    lines = read_text(fls).splitlines()
    pwd = next((Path(line[4:]) for line in lines if line.startswith("PWD ")), Path(fls).resolve().parent)
    sources = {Path(bib).resolve()}
    for line in lines:
        if line.startswith("INPUT "):
            path = Path(line[6:].strip('"'))
            if path.suffix.lower() in {".tex", ".bib"}:
                sources.add(path if path.is_absolute() else pwd / path)
    oldest = min(path.stat().st_mtime_ns for path in records)
    if any(not path.is_file() or path.stat().st_mtime_ns > oldest for path in sources):
        raise ValueError("Citation records are stale or sources are missing. Recompile, then audit again.")


def audit(args):
    data = Path(args.bib).read_bytes()
    text = data.decode("utf-8")
    entries = parse(text)
    notes, keys = ["Local scan only: every record still needs source verification, including records with no flagged issues."], None
    if args.keys:
        keys = set(args.keys)
        scope = "explicit-keys"
    elif args.scope == "cited":
        if not args.citations or not args.fls:
            raise ValueError("Cited scope requires --aux/--bcf and --fls from a successful fresh compile")
        keys, files = citation_keys(args.citations)
        check_freshness(args.fls, files, args.bib)
        if not keys:
            raise ValueError("No citation keys found; refusing to silently audit everything")
        if "*" in keys:
            keys = None
            notes.append("The citation records include nocite{*}; all entries are selected.")
        scope = "cited"
    else:
        scope = "all"
    rules = json.loads(read_text(args.rules))
    counts = collections.Counter(entry.key for entry in entries)
    selected = [entry for entry in entries if keys is None or entry.key in keys]
    issues, records = [], []
    for entry in selected:
        raw = {name: text[field.start:field.end] for name, field in entry.fields.items()}
        values = {name: literal(value) for name, value in raw.items()}
        record = {"key": entry.key, "occurrence": entry.occurrence, "line": entry.line,
                  "type": entry.kind, "fields": raw,
                  "checks": {name: {"status": "unresolved"}
                             for name in dict.fromkeys(COMMON_CHECKS + TYPE_CHECKS.get(entry.kind, ()) + tuple(raw))}}
        records.append(record)

        def flag(code, field, message, suggestion=None, source_url=None):
            item = {"key": entry.key, "occurrence": entry.occurrence, "line": entry.line,
                    "code": code, "field": field, "message": message}
            if suggestion is not None:
                item["suggestion"] = suggestion
            if source_url:
                item["venue_source_url"] = source_url
            issues.append(item)

        if counts[entry.key] > 1:
            flag("duplicate_key", None, "Select an occurrence explicitly; do not collapse duplicate records.")
        for name, value in values.items():
            if value is None:
                flag("unresolved_expression", name, "Macro or concatenation preserved; verify its resolved value manually.")
        preprint = bool(re.search(r"arxiv|biorxiv|medrxiv|preprint", " ".join(plain(v) for v in values.values()), re.I))
        if preprint:
            flag("publication_lookup", None, "Check for a peer-reviewed published version of the same work.")
        # Review candidates, not a claim that every publisher assigns these fields.
        required = ["title", "author", "year"]
        if entry.kind == "article":
            required += ["journal"]
            if not preprint:
                required += ["volume", "number", "pages"]
        elif entry.kind == "inproceedings":
            required += ["booktitle", "volume", "number", "pages"]
        inherited = any(name in raw for name in ("crossref", "xref", "xdata"))
        if inherited:
            flag("inherited_fields", None, "Resolve inherited fields before treating missing values as omissions.")
        for name in required:
            if name not in raw or values.get(name) == "":
                if name == "year" and values.get("date"):
                    continue
                if name == "pages" and (values.get("eid") or values.get("article-number")):
                    continue
                message = "Verify missing field against the corresponding published version."
                if name in {"volume", "number", "pages"}:
                    message += " It may be unassigned or not applicable; do not invent it."
                if name == "pages" and entry.kind == "inproceedings":
                    message += " Check the official paper/BibTeX, not PDF length; an unpaginated record may legitimately omit pages."
                if inherited:
                    message += " It may be inherited."
                flag("field_to_verify", name, message)
        for field_name in ("publisher", "organization", "journal"):
            value = " ".join(plain(values.get(field_name)).split())
            candidates = rules.get("journal_names" if field_name == "journal" else "publisher_names", [])
            for canonical in candidates:
                if value.casefold() == canonical.casefold() and value != canonical:
                    flag("metadata_case", field_name, "Use the verified official spelling and capitalization.", canonical)
        organization = plain(values.get("organization")).strip().casefold()
        if organization in {"pmlr", "springer", "springer nature"}:
            flag("publisher_role", "organization",
                 "This name normally identifies the publisher. Verify publisher versus organizer; avoid printing duplicate roles.")
        if entry.kind == "article" and values.get("booktitle"):
            flag("entry_type", "@type", "A conference record may require inproceedings; confirm the publication.")
        if entry.kind == "inproceedings" and values.get("journal"):
            flag("entry_type", "journal", "Confirm whether journal should be booktitle.")
        for field_name in ("journal", "booktitle"):
            venue = " ".join(plain(values.get(field_name)).split())
            if not venue:
                continue
            if re.search(r"\b(workshops?|findings|challenges?|companion|tutorials?|demonstrations?|industry|student research)\b"
                         r"|\b(part|volume|vol\.?)\s+(?:[0-9]+|[IVX]+)\b|\((?:[0-9]{1,2}|[IVX]+)\)"
                         r"|\b(?:IJCAI[ /-]+ECAI|ACL[ /-]+(?:IJCNLP|COLING)|(?:IJCNLP|COLING)[ /-]+ACL)\b", venue, re.I):
                flag("venue_variant_review", field_name,
                     "Verify the exact proceedings/track/part; preserve its identity when expanding the venue name.")
                continue
            matched = False
            for rule in rules.get("venues", []):
                if venue == rule["name"] or any(re.fullmatch(pattern, venue, re.I) for pattern in rule["match"]):
                    matched = True
                    if entry.kind == "article" and rule.get("type") == "inproceedings":
                        flag("entry_type", "@type", "This venue is a conference; verify the entry type.")
                    if venue != rule["name"]:
                        flag("venue_style", field_name, "Optional project convention; preserve the requested venue style.",
                             rule["name"], rule.get("source_url"))
                    break
            known_journal = field_name == "journal" and any(
                venue.casefold() == name.casefold() for name in rules.get("journal_names", []))
            if not matched and not known_journal:
                flag("venue_lookup", field_name,
                     "Venue is not covered by the local rules. Verify its official full name and publication identity; do not skip or guess.")
        title = values.get("title")
        if title:
            for match in re.finditer(r"\{([A-Za-z][A-Za-z0-9 +/.-]*)([:;])\}", title):
                flag("title_punctuation_protection", "title",
                     "Protect the model/acronym separately from punctuation; a protected colon can alter capitalization after it.",
                     "{" + match[1] + "}" + match[2])
            visible, protected, depth = [], [], 0
            for char in title:
                if char == "{":
                    depth += 1
                elif char == "}":
                    depth -= 1
                else:
                    visible.append(char)
                    protected.append(depth > 0)
            visible = "".join(visible)
            for token in rules.get("protected_terms", []):
                for match in re.finditer(r"(?<!\w)" + re.escape(token) + r"(?!\w)", visible, re.I):
                    if match[0] != token:
                        flag("title_case", "title", f"Verify the official spelling of {match[0]}.", token)
                    if not all(protected[match.start():match.end()]):
                        flag("title_protection", "title", f"Check brace protection for {token} under the manuscript's bibliography style.", "{" + token + "}")
            for match in re.finditer(r"\b(?:[A-Z][A-Z0-9]{1,}|[A-Z][a-z]+[A-Z][A-Za-z0-9]*)\b", visible):
                if match[0] not in rules.get("protected_terms", []) and not all(protected[match.start():match.end()]):
                    flag("title_token_review", "title", f"Verify whether {match[0]} needs case protection.")
    missing = sorted((keys or set()) - set(counts))
    report = {"bib": Path(args.bib).name, "bib_sha256": digest(data), "scope": scope,
              "notes": notes, "missing_keys_in_this_bib": missing, "records": records, "issues": issues}
    write_json(args.out, report)
    print(f"Scanned {len(records)} records locally; {len(issues)} review items; {len(missing)} keys absent from this .bib. Source verification is pending.")


def review(args):
    """Check review coverage and declared evidence, not the truth of source content."""
    audit_report = json.loads(read_text(args.audit))
    result = json.loads(read_text(args.review))
    if result.get("bib_sha256") != audit_report["bib_sha256"]:
        raise ValueError("Review does not match this bibliography snapshot")
    expected = {(r["key"], r["occurrence"]): r for r in audit_report["records"]}
    rows = result["reviews"]
    reviewed = {(r["key"], r["occurrence"]): r for r in rows}
    if len(reviewed) != len(rows) or reviewed.keys() - expected.keys():
        raise ValueError("Duplicate or out-of-scope review entries")
    pending, corrections = [], 0
    statuses = {"verified", "correction_needed", "not_assigned", "not_applicable", "unresolved"}
    core = {"publication", "@type", "title", "author", "year", "journal", "booktitle"}
    for key, record in expected.items():
        checks = reviewed.get(key, {}).get("checks", {})
        if not record.get("checks"):
            raise ValueError("Audit has no verification checklist; rerun audit")
        if checks.keys() - record["checks"].keys():
            raise ValueError(f"Unknown review fields: {key}")
        for field in record["checks"]:
            check = checks.get(field, {"status": "unresolved"})
            status = check["status"]
            if status not in statuses:
                raise ValueError(f"Invalid review status: {key}.{field}")
            if status == "unresolved":
                pending.append(f"{key[0]}[{key[1]}].{field}")
                continue
            url = urllib.parse.urlparse(check.get("source_url", ""))
            if not (url.scheme == "https" and url.netloc and check.get("reason")):
                raise ValueError(f"Resolved checks require an HTTPS source and reason: {key}.{field}")
            current = record["type"] if field == "@type" else record["fields"].get(field)
            if check.get("via"):
                aliases = {"year": ("date",), "pages": ("eid", "article-number", "articleno")}
                if check["via"] not in aliases.get(field, ()) or check["via"] not in record["fields"]:
                    raise ValueError(f"Invalid alternative field: {key}.{field}")
                current = record["fields"][check["via"]]
            if "resolved" in check:
                inherited = any(name in record["fields"] for name in ("crossref", "xref", "xdata"))
                if field in {"publication", "@type"} or not (
                        (current is None and inherited) or (current is not None and literal(current) is None)):
                    raise ValueError(f"Resolved values are only for inherited fields or expressions: {key}.{field}")
                current = check["resolved"]
            if status in {"not_assigned", "not_applicable"}:
                if field in core or (current is not None and literal(current) != ""):
                    raise ValueError(f"Cannot exempt a core field or silently keep a populated field: {key}.{field}")
            else:
                if "expected" not in check:
                    raise ValueError(f"Record the verified expected value: {key}.{field}")
                if field == "publication" and check["expected"] not in {
                        "peer_reviewed_published", "accepted_online", "preprint", "dataset"}:
                    raise ValueError(f"Invalid publication status: {key}")
                if status == "verified" and field not in {"publication", "@type"} and current is not None and literal(current) is None:
                    raise ValueError(f"Resolve the BibTeX expression before verification: {key}.{field}")
                if status == "verified" and field != "publication" and (current is None or check["expected"] != current):
                    raise ValueError(f"Verified value differs from the bibliography: {key}.{field}")
                if status == "correction_needed":
                    if check["expected"] == current:
                        raise ValueError(f"Correction does not change the field: {key}.{field}")
                    corrections += 1
    print(f"Review coverage: {len(reviewed)}/{len(expected)} entries; {corrections} proposed corrections; {len(pending)} unresolved checks.")
    if pending:
        print("Unresolved: " + ", ".join(pending))
        raise ValueError("Review is incomplete. Report unresolved checks; do not claim full verification.")
    print("Coverage complete. Source accuracy remains the reviewer's responsibility; no bibliography changes were made.")


def lookup(args):
    report = json.loads(read_text(args.audit))
    records = [r for r in report["records"] if not args.keys or r["key"] in args.keys]
    provider = getattr(args, "provider", "dblp")
    results = []
    for record in records:
        values = {key: literal(value) for key, value in record["fields"].items()}
        doi = plain(values.get("doi")).strip()
        doi = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", doi, flags=re.I)
        queries = []
        if provider == "dblp":
            term = plain(values.get("title")).strip() or doi
            if term:
                queries.append("https://dblp.org/search/publ/api?" + urllib.parse.urlencode({
                    "q": term, "format": "json", "h": 5, "c": 0}))
        elif doi:
            queries.append("https://api.crossref.org/works/" + urllib.parse.quote(doi, safe=""))
        if provider == "crossref" and values.get("title"):
            queries.append("https://api.crossref.org/works?" + urllib.parse.urlencode({
                "query.bibliographic": plain(values["title"]), "rows": 3}))
        result = {"key": record["key"], "occurrence": record["occurrence"],
                  "identity_verified": False, "publication_status": "unverified", "queries": []}
        for url in queries:
            request_url = url
            mailto = os.environ.get("CROSSREF_MAILTO")
            if mailto and provider == "crossref":
                request_url += ("&" if "?" in url else "?") + urllib.parse.urlencode({"mailto": mailto})
            request = urllib.request.Request(request_url, headers={"User-Agent": "ref-check/0.1", "Accept": "application/json"})
            query = {"provider": provider, "url": url, "candidates": []}
            try:
                with urllib.request.urlopen(request, timeout=20) as response:
                    payload = json.load(response)
                if provider == "dblp":
                    hits = payload["result"]["hits"].get("hit", [])
                    if isinstance(hits, dict):
                        hits = [hits]
                    for hit in hits:
                        item = hit["info"]
                        candidate = {key: item[key] for key in (
                            "key", "title", "authors", "venue", "type", "year", "volume",
                            "number", "pages", "publisher", "doi", "ee", "url"
                        ) if key in item}
                        if item.get("key"):
                            candidate["bibtex_url"] = "https://dblp.org/rec/" + urllib.parse.quote(item["key"], safe="/") + ".bib"
                        query["candidates"].append(candidate)
                else:
                    message = payload["message"]
                    for item in message.get("items", [message]):
                        query["candidates"].append({key: item[key] for key in (
                            "DOI", "URL", "type", "title", "author", "container-title", "volume", "issue",
                            "page", "article-number", "published", "published-print", "published-online", "relation"
                        ) if key in item})
            except (urllib.error.URLError, TimeoutError, ValueError, KeyError, OSError) as error:
                query["error"] = type(error).__name__
                if isinstance(error, urllib.error.HTTPError):
                    query["http_status"] = error.code
            result["queries"].append(query)
            time.sleep(0.2)
        results.append(result)
        count = sum(len(q["candidates"]) for q in result["queries"])
        failed = sum("error" in q for q in result["queries"])
        print(f"Lookup finished for {record['key']} ({record['occurrence']}): {count} candidates, {failed} failed queries; verification required.")
    write_json(args.out, {"bib_sha256": report["bib_sha256"], "results": results})


def patched(text, plan):
    entries = {(entry.key, entry.occurrence): entry for entry in parse(text)}
    edits, additions, seen, renames = [], {}, set(), set()
    for change in plan["changes"]:
        key = (change["key"], change["occurrence"])
        if key not in entries:
            raise ValueError(f"Entry occurrence not found: {key}")
        entry = entries[key]
        name = change["field"].lower()
        if (key, name) in seen:
            raise ValueError("Multiple changes to the same field")
        seen.add((key, name))
        if change.get("kind") == "style":
            if not change.get("reason"):
                raise ValueError("Style changes require a reason or agreed project convention")
        elif change.get("kind") == "metadata":
            url = urllib.parse.urlparse(change.get("source_url", ""))
            if not (url.scheme == "https" and url.netloc and change.get("identity_verified") is True
                    and change.get("publication_status") in {"peer_reviewed_published", "accepted_online", "preprint", "dataset"}
                    and change.get("reason")):
                raise ValueError("Metadata changes require verified identity, publication status, HTTPS source, and reason")
        else:
            raise ValueError("Change kind must be metadata or style")
        after = change["after"]
        if not isinstance(after, str) or not after:
            raise ValueError("after must be a non-empty raw BibTeX value; deletion is a manual operation")
        if name == "@type":
            if (change["before"] != entry.kind or not re.fullmatch(r"[a-z]+", after)
                    or after in {"comment", "preamble", "string"}):
                raise ValueError("Entry type or expected old type is invalid")
            edits.append((entry.type_start, entry.type_end, after))
            continue
        if not re.fullmatch(r"[a-z][a-z0-9_:-]*", name):
            raise ValueError("Invalid field name")
        if value_end(after, 0) != len(after):
            raise ValueError("after must contain exactly one complete BibTeX value")
        field = entry.fields.get(name)
        old = text[field.start:field.end] if field else None
        if change["before"] != old:
            raise ValueError(f"Old value does not match: {entry.key}.{name}")
        rename = change.get("rename_to")
        if rename:
            if not field or rename in entry.fields or not re.fullmatch(r"[a-z][a-z0-9_:-]*", rename):
                raise ValueError("Invalid field rename or destination already exists")
            if (key, rename) in renames:
                raise ValueError("Conflicting rename destinations")
            renames.add((key, rename))
            edits.append((field.name_start, field.name_end, rename))
        if field:
            edits.append((field.start, field.end, after))
        else:
            additions.setdefault(key, []).append((name, after))
    if renames & seen:
        raise ValueError("A renamed field is also being changed or inserted")
    newline = "\r\n" if "\r\n" in text else "\n"
    for key, fields in additions.items():
        entry = entries[key]
        if entry.fields:
            last = list(entry.fields.values())[-1]
            if last.comma is None:
                edits.append((last.end, last.end, ","))
        prefix = "" if entry.close > 0 and text[entry.close - 1] == "\n" else newline
        edits.append((entry.close, entry.close, prefix + "".join(f"  {name}={value},{newline}" for name, value in fields)))
    for start, end, value in sorted(edits, key=lambda item: (item[0], item[1]), reverse=True):
        text = text[:start] + value + text[end:]
    parse(text)
    return text


def apply(args):
    path = Path(args.bib).resolve()
    data = path.read_bytes()
    plan = json.loads(read_text(args.plan))
    if plan.get("bib_sha256") != digest(data):
        raise ValueError("Bibliography has changed since review; regenerate the plan before applying")
    text = data.decode("utf-8")
    result = patched(text, plan)
    sys.stdout.writelines(difflib.unified_diff(text.splitlines(True), result.splitlines(True),
                                            fromfile="a/" + path.name, tofile="b/" + path.name))
    if not args.write or result == text:
        return
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".ref-check-", delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(result.encode("utf-8"))
            stream.flush()
            os.fsync(stream.fileno())
        temporary.chmod(path.stat().st_mode)
        if path.read_bytes() != data:
            raise ValueError("Bibliography changed during apply; no changes written")
        os.replace(temporary, path)
    finally:
        if temporary and temporary.exists():
            temporary.unlink()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    audit_parser = commands.add_parser("audit", help="Read-only scoped audit")
    audit_parser.add_argument("--bib", required=True)
    audit_parser.add_argument("--scope", choices=["cited", "all"], default="cited")
    group = audit_parser.add_mutually_exclusive_group()
    group.add_argument("--aux", dest="citations")
    group.add_argument("--bcf", dest="citations")
    audit_parser.add_argument("--fls")
    audit_parser.add_argument("--keys", nargs="+")
    audit_parser.add_argument("--rules", default=str(RULES))
    audit_parser.add_argument("--out", required=True)
    lookup_parser = commands.add_parser("lookup", help="Retrieve unverified DBLP candidates, with an explicit Crossref fallback")
    lookup_parser.add_argument("--provider", choices=["dblp", "crossref"], default="dblp")
    lookup_parser.add_argument("--audit", required=True)
    lookup_parser.add_argument("--keys", nargs="+")
    lookup_parser.add_argument("--out", required=True)
    review_parser = commands.add_parser("review", help="Check per-entry, per-field verification coverage")
    review_parser.add_argument("--audit", required=True)
    review_parser.add_argument("--review", required=True)
    apply_parser = commands.add_parser("apply", help="Preview a reviewed plan; add --write to save")
    apply_parser.add_argument("--bib", required=True)
    apply_parser.add_argument("--plan", required=True)
    apply_parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    try:
        {"audit": audit, "lookup": lookup, "review": review, "apply": apply}[args.command](args)
    except (ValueError, OSError, KeyError, TypeError, ET.ParseError) as error:
        parser.exit(2, f"ref-check: {error}\n")


if __name__ == "__main__":
    main()
