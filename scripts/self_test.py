#!/usr/bin/env python3
"""Offline checks in temporary directories; never touch a manuscript or real install."""
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
import sys
from types import SimpleNamespace
from unittest.mock import patch

sys.dont_write_bytecode = True
import install
import ref_check as ref


def check():
    sample = ('\ufeff% @article{ignored,title={Ignored}}\r\n'
              '@string{venue = "Example Journal"}\r\n'
              '@comment{Ignored {nested} record}\r\n'
              '@article{demo,\r\n'
              '  title={A {SAM} study:\r\n nested {groups}},\r\n'
              '  author="Doe, A.",\r\n'
              '  journal=venue # " Part A",\r\n'
              '  year={2024} % keep this comment\r\n}\r\n'
              '@article(demo, title="Another {BEiT} study",year=2025)\r\n'
              '@article{unused, title={Unused example}, year={2025}}\r\n')
    entries = ref.parse(sample)
    assert len(entries) == 3 and entries[1].occurrence == 2
    assert ref.literal('{A {SAM} study}') == 'A {SAM} study'
    assert ref.literal('venue # " Part A"') is None
    change = {"key": "demo", "occurrence": 1, "field": "number", "before": None,
              "after": "{1}", "kind": "metadata", "identity_verified": True,
              "source_url": "https://example.org/record", "publication_status": "peer_reviewed_published",
              "reason": "Synthetic test evidence; not a real publication"}
    updated = ref.patched(sample, {"changes": [change]})
    assert 'year={2024}, % keep this comment\r\n' in updated
    assert '  number={1},\r\n' in updated
    assert updated[updated.index('@article(demo'):] == sample[sample.index('@article(demo'):]
    assert "\n" not in updated.replace("\r\n", "")
    assert ref.patched(updated, {"changes": []}) == updated
    bad = dict(change, identity_verified=False)
    try:
        ref.patched(sample, {"changes": [bad]})
        raise AssertionError("Unverified metadata accepted")
    except ValueError:
        pass
    for invalid in ('@article{a,title={broken}', '@article{a,title={X}, title={Y}}'):
        try:
            ref.parse(invalid)
            raise AssertionError("Invalid BibTeX accepted")
        except ValueError:
            pass
    rename = {"key": "demo", "occurrence": 1, "field": "journal", "before": 'venue # " Part A"',
              "after": "{{Example Conference}}", "rename_to": "booktitle", "kind": "metadata",
              "identity_verified": True, "source_url": "https://example.org/record",
              "publication_status": "peer_reviewed_published", "reason": "Synthetic conference"}
    renamed = ref.patched(sample, {"changes": [rename]})
    assert "booktitle={{Example Conference}}" in renamed
    assert "journal=" not in renamed
    with tempfile.TemporaryDirectory(prefix="ref-check-test-") as directory:
        root = Path(directory)
        bib, tex, aux, child, fls = (root / name for name in ("refs.bib", "main.tex", "main.aux", "child.aux", "main.fls"))
        bib.write_bytes(sample.encode("utf-8"))
        tex.write_text("Synthetic source", encoding="utf-8")
        aux.write_text('\\citation{demo}\n\\@input{child.aux}\n', encoding="utf-8")
        child.write_text('\\citation{another}\n', encoding="utf-8")
        fls.write_text(f'PWD {root}\nINPUT main.tex\nINPUT refs.bib\n', encoding="utf-8")
        newest = max(tex.stat().st_mtime_ns, bib.stat().st_mtime_ns) + 1_000_000_000
        for path in (aux, child):
            os.utime(path, ns=(newest, newest))
        keys, files = ref.citation_keys(aux)
        assert keys == {"demo", "another"} and len(files) == 2
        bcf = root / "main.bcf"
        bcf.write_text('<bcf:root xmlns:bcf="urn:test"><bcf:citekey>demo</bcf:citekey></bcf:root>', encoding="utf-8")
        assert ref.citation_keys(bcf)[0] == {"demo"}
        ref.check_freshness(fls, files, bib)
        out = root / "audit.json"
        args = SimpleNamespace(bib=str(bib), keys=None, scope="cited", citations=str(aux), fls=str(fls), rules=str(ref.RULES), out=str(out))
        ref.audit(args)
        report = json.loads(out.read_text(encoding="utf-8"))
        assert len(report["records"]) == 2 and report["missing_keys_in_this_bib"] == ["another"]
        assert all(record["key"] != "unused" for record in report["records"])
        assert not any(str(root) in json.dumps(item) for item in report["records"])
        evidence = root / "evidence.json"
        network_args = SimpleNamespace(audit=str(out), keys=["demo"], out=str(evidence))
        with patch("urllib.request.urlopen", side_effect=ref.urllib.error.URLError("offline")), patch("time.sleep"):
            ref.lookup(network_args)
        lookup_result = json.loads(evidence.read_text(encoding="utf-8"))
        assert lookup_result["results"][0]["identity_verified"] is False
        assert lookup_result["results"][0]["queries"][0]["error"] == "URLError"
        # DBLP is the default, including empty results; discovery never verifies peer review.
        for provider, payload, expected_count in (
            ("dblp", {"result": {"hits": {"hit": [{"info": {"key": "conf/demo/Doe24", "title": "Example", "year": "2024", "type": "Conference and Workshop Papers"}}]}}}, 1),
            ("dblp", {"result": {"hits": {"hit": {"info": {"key": "journals/corr/Doe24", "type": "Informal Publications"}}}}}, 1),
            ("dblp", {"result": {"hits": {"@total": "0"}}}, 0),
            ("crossref", {"message": {"items": [{"DOI": "10.1234/example", "published": {"date-parts": [[2025]]}}]}}, 1),
        ):
            network_args.provider = provider
            with patch("urllib.request.urlopen", side_effect=lambda *a, **kw: io.StringIO(json.dumps(payload))) as request, patch("time.sleep"), patch.dict(os.environ, {"CROSSREF_MAILTO": "test@example.org"}):
                ref.lookup(network_args)
            result = json.loads(evidence.read_text(encoding="utf-8"))["results"][0]
            assert result["identity_verified"] is False and result["publication_status"] == "unverified"
            query = result["queries"][0]
            assert len(query["candidates"]) == expected_count and query["provider"] == provider
            request_url = request.call_args.args[0].full_url
            assert ("dblp.org/search/publ/api" in request_url) == (provider == "dblp")
            assert ("mailto=" in request_url) == (provider == "crossref")
            if provider == "dblp" and expected_count:
                assert query["candidates"][0]["bibtex_url"].endswith(query["candidates"][0]["key"] + ".bib")
        os.utime(tex, ns=(newest + 2_000_000_000, newest + 2_000_000_000))
        try:
            ref.check_freshness(fls, files, bib)
            raise AssertionError("Stale records accepted")
        except ValueError:
            pass
        plan = root / "plan.json"
        plan.write_text(json.dumps({"bib_sha256": hashlib.sha256(bib.read_bytes()).hexdigest(), "changes": [change]}), encoding="utf-8")
        args = SimpleNamespace(bib=str(bib), plan=str(plan), write=False)
        ref.apply(args)
        assert bib.read_bytes() == sample.encode("utf-8")
        args.write = True
        ref.apply(args)
        assert bib.read_bytes() == updated.encode("utf-8")
        try:
            ref.apply(args)
            raise AssertionError("Stale plan accepted twice")
        except ValueError:
            pass
        venue_cases = {
            "blip2_icml2023": ("ICML", "Proceedings of the International Conference on Machine Learning (ICML)"),
            "acl": ("ACL", "Proceedings of the Annual Meeting of the Association for Computational Linguistics (ACL)"),
            "emnlp": ("EMNLP", "Proceedings of the Conference on Empirical Methods in Natural Language Processing (EMNLP)"),
            "miccai": ("MICCAI", "International Conference on Medical Image Computing and Computer Assisted Intervention (MICCAI)"),
            "ijcai": ("IJCAI", "Proceedings of the International Joint Conference on Artificial Intelligence (IJCAI)"),
            "eccv": ("ECCV", "European Conference on Computer Vision (ECCV)"),
            "aaai": ("AAAI", "Proceedings of the AAAI Conference on Artificial Intelligence (AAAI)"),
            "ipmi": ("IPMI", "International Conference on Information Processing in Medical Imaging (IPMI)")
        }
        venue_inputs = {key: pair[0] for key, pair in venue_cases.items()}
        venue_inputs.update({
            "icml_full": "Proceedings of the 40th International Conference on Machine Learning",
            "icml_year": "ICML 2023",
            "icml_braces": "{ICML}",
            "emnlp_full": "Proceedings of the 2023 Conference on Empirical Methods in Natural Language Processing",
            "miccai_full": "International Conference on Medical Image Computing and Computer-Assisted Intervention",
            "eccv_book": "Computer Vision – ECCV 2024",
            "unknown": "KDD",
            "findings": "Findings of the Association for Computational Linguistics: ACL 2023",
            "workshop": "Proceedings of the IEEE/CVF Conference on Computer Vision and Pattern Recognition Workshops",
            "part": "{MICCAI} {(2)}",
            "acl_volume": "Proceedings of the 61st Annual Meeting of the Association for Computational Linguistics (Volume 1: Long Papers)",
            "joint": "IJCAI-ECAI 2022"
        })
        rules = json.loads(ref.read_text(ref.RULES))["venues"]
        venue_inputs.update({f"canonical_{i}": rule["name"] for i, rule in enumerate(rules)})
        venue_bib = root / "venues.bib"
        venue_bib.write_text("\n".join(
            f"@inproceedings{{{key}, title={{Example}}, author={{Doe, J.}}, year={{2023}}, booktitle={{{venue}}}}}"
            for key, venue in venue_inputs.items()) + """
@article{wrong_type, title={Example}, author={Doe, J.}, year={2023}, journal={ICML}}
@inproceedings{clip_case, title={Example}, author={Doe, J.}, year={2021}, booktitle={ICML}, pages={8748--8763}, organization={PmLR}}
@inproceedings{iclr_missing, title={Example}, author={Doe, J.}, year={2025}, booktitle={ICLR}}
@inproceedings{iclr_range, title={Example}, author={Doe, J.}, year={2025}, booktitle={ICLR}, pages={1--78}}
@inproceedings{colon_case, title={{BLIP-2:} Bootstrapping language models}, author={Doe, J.}, year={2023}, booktitle={ICML}}
@article{journal_case, title={Example}, author={Doe, J.}, year={2025}, journal={Medical image analysis}, volume={1}, pages={12345}}
@article{unknown_journal, title={Example}, author={Doe, J.}, year={2025}, journal={Transactions on Unlisted Research Journal}}
@article{numbered_journal, title={Example}, author={Doe, J.}, year={2025}, journal={Example Journal}, volume={12}, number={3}, pages={45--61}, publisher={Example Press}, organization={Example Society}}
@inproceedings{unknown_conference, title={Example}, author={Doe, J.}, year={2025}, booktitle={Conference on Unlisted Research}, publisher={Example Press}, organization={Example Society}}
@article{alternate_journal, title={Example}, author={Doe, J.}, date={2025-01-02}, journal={Example Journal}, eid={e123}}
@article{inherited_journal, title={Example}, author={Doe, J.}, year=publication_year, journal={Example Journal}, crossref={parent}}
""", encoding="utf-8")
        venue_before = venue_bib.read_bytes()
        venue_out = root / "venues.json"
        ref.audit(SimpleNamespace(bib=str(venue_bib), keys=None, scope="all", rules=str(ref.RULES), out=str(venue_out)))
        venue_report = json.loads(venue_out.read_text(encoding="utf-8"))
        findings = venue_report["issues"]
        suggestions = {item["key"]: item["suggestion"] for item in findings if item["code"] == "venue_style"}
        for key, (_, expected) in venue_cases.items():
            assert suggestions[key] == expected, key
        for key, base in {"icml_full": "blip2_icml2023", "icml_year": "blip2_icml2023", "icml_braces": "blip2_icml2023",
                          "emnlp_full": "emnlp", "miccai_full": "miccai", "eccv_book": "eccv"}.items():
            assert suggestions[key] == venue_cases[base][1], key
        assert any(item["key"] == "wrong_type" and item["code"] == "entry_type" for item in findings)
        assert any(item["key"] == "unknown" and item["code"] == "venue_lookup" for item in findings)
        for key in ("findings", "workshop", "part", "acl_volume", "joint"):
            assert key not in suggestions
            assert any(item["key"] == key and item["code"] == "venue_variant_review" for item in findings), key
        assert not any(item["key"].startswith("canonical_") and item["code"].startswith("venue_") for item in findings)
        missing = {(item["key"], item["field"]) for item in findings if item["code"] == "field_to_verify"}
        assert ("blip2_icml2023", "pages") in missing and ("blip2_icml2023", "volume") in missing
        assert ("iclr_missing", "pages") in missing and ("iclr_missing", "volume") in missing
        for key in ("unknown_conference", "unknown_journal"):
            assert all((key, field) in missing for field in ("volume", "number", "pages"))
            assert any(item["key"] == key and item["code"] == "venue_lookup" for item in findings)
        assert ("clip_case", "pages") not in missing
        records = {item["key"]: item for item in venue_report["records"]}
        assert records["iclr_range"]["checks"]["pages"]["status"] == "unresolved"
        for key in ("unknown_conference", "numbered_journal"):
            assert all(records[key]["checks"][field]["status"] == "unresolved"
                       for field in ("year", "volume", "number", "pages", "publisher", "organization"))
        assert any(item["key"] == "clip_case" and item.get("suggestion") == "PMLR" for item in findings)
        assert any(item["key"] == "clip_case" and item["code"] == "publisher_role" for item in findings)
        assert any(item["key"] == "colon_case" and item.get("suggestion") == "{BLIP-2}:" for item in findings)
        assert any(item["key"] == "journal_case" and item.get("suggestion") == "Medical Image Analysis" for item in findings)
        assert venue_bib.read_bytes() == venue_before
        # One generic review exercises both publication types, independent of venue dictionaries.
        review_audit = root / "review-audit.json"
        selected = [records[key] for key in ("numbered_journal", "unknown_conference", "alternate_journal", "inherited_journal")]
        review_audit.write_text(json.dumps(dict(venue_report, records=selected)), encoding="utf-8")
        completed = {"bib_sha256": venue_report["bib_sha256"], "reviews": []}
        for record in selected:
            checks = {}
            for field in record["checks"]:
                value = record["type"] if field == "@type" else record["fields"].get(field)
                extra = {}
                if record["key"] == "alternate_journal" and field in ("year", "pages"):
                    via = "date" if field == "year" else "eid"
                    value, extra = record["fields"][via], {"via": via}
                if record["key"] == "inherited_journal" and field in ("year", "volume"):
                    value = "{2025}" if field == "year" else "{8}"
                    extra = {"resolved": value}
                checks[field] = {"status": "verified" if value is not None or field == "publication" else "not_applicable",
                                 "source_url": "https://example.org/official-record",
                                 "reason": "Synthetic verified publication record; never evidence for a real paper.", **extra}
                if checks[field]["status"] == "verified":
                    checks[field]["expected"] = "peer_reviewed_published" if field == "publication" else value
            completed["reviews"].append({"key": record["key"], "occurrence": record["occurrence"], "checks": checks})
        review_path = root / "review.json"
        review_args = SimpleNamespace(audit=str(review_audit), review=str(review_path))
        review_path.write_text(json.dumps(completed), encoding="utf-8")
        ref.review(review_args)
        for scenario in ("missing_entry", "missing_field", "no_source", "wrong_value", "swapped_role", "invented_exemption", "fake_resolution", "stale"):
            broken = json.loads(json.dumps(completed))
            first = broken["reviews"][0]["checks"]
            if scenario == "missing_entry":
                broken["reviews"].pop()
            elif scenario == "missing_field":
                del first["organization"]
            elif scenario == "no_source":
                del first["journal"]["source_url"]
            elif scenario == "wrong_value":
                first["volume"]["expected"] = "{99}"
            elif scenario == "swapped_role":
                first["organization"]["expected"] = first["publisher"]["expected"]
            elif scenario == "invented_exemption":
                first["pages"]["status"] = "not_assigned"
            elif scenario == "fake_resolution":
                first["volume"]["resolved"] = "{99}"
            else:
                broken["bib_sha256"] = "stale"
            review_path.write_text(json.dumps(broken), encoding="utf-8")
            try:
                ref.review(review_args)
                raise AssertionError(f"Invalid review accepted: {scenario}")
            except ValueError:
                pass
        environment = {"AGENT_SKILLS_DIR": str(root / "shared"), "CODEX_HOME": str(root / "codex"),
                       "CLAUDE_CONFIG_DIR": str(root / "claude")}
        with patch.dict(os.environ, environment):
            install.install(False)
            assert not (root / "shared").exists()
            install.install(True)
            install.install(True)
            target = root / "shared" / "ref-check"
            assert os.path.samefile(root / "codex" / "skills" / "ref-check", target)
            assert os.path.samefile(root / "claude" / "skills" / "ref-check", target)
            (target / "SKILL.md").write_text("Do not overwrite", encoding="utf-8")
            try:
                install.install(True)
                raise AssertionError("Different existing install overwritten")
            except ValueError:
                assert (target / "SKILL.md").read_text(encoding="utf-8") == "Do not overwrite"
    print("Checks passed: parsing, citation scope, generic journal/conference checks, review coverage, metadata/case, freshness, preview/apply, shared installation.")


if __name__ == "__main__":
    with contextlib.redirect_stdout(io.StringIO()) as output:
        check()
    print(output.getvalue().splitlines()[-1])
