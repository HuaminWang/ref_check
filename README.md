# Ref-check

ref-check is an agent skill for accurate, consistent BibTeX references. It verifies publication details, checks entry types and missing fields, standardizes venue names, and protects title capitalization. Enjoy cleaner references and get started!

ref-check 是一个用于规范 BibTeX 参考文献的 agent skill。它核对出版信息，检查条目类型与缺失字段，统一会议和期刊名称，并保护标题大小写。让参考文献更规范，现在就开始使用吧！

## News

- **2026-12-09** — Initial release.
- **2026-12-01** — Initial version for Codex and Claude Code.

## Installation

**Recommended:** Simply ask Codex or Claude Code:

```text
Install the ref-check skill from https://github.com/HuaminWang/ref_check
using the repository's installer.
```

**Manual installation:** Requires Python 3.10+. Download or clone this
repository, then run the following command from the repository root:

**Linux / macOS / SSH**

```bash
python3 scripts/install.py --write
```

**Windows**

```powershell
python scripts/install.py --write
```

Paths are detected automatically; no environment setup is needed.
Both agents link to one shared copy in `~/.agents/skills/ref-check`.
Restart the agent session if the skill does not appear.

## Usage

| Codex | Claude Code |
| --- | --- |
| `$ref-check` | `/ref-check` |

Invoke the skill directly, add a request, or ask in plain language:

```text
$ref-check Check refs.bib and show proposed changes.
```

You can also say: “Check my references with ref-check.” The agent runs the checks for you.

## How it works

1. Find the references cited in your manuscript.
2. Start with DBLP BibTeX, verify the linked official publication, and check every record's names and assigned fields. Use publisher records or Crossref when DBLP has no suitable entry.
3. Show proposed changes, apply authorized edits, and check the compiled bibliography.

Every record gets a verification checklist; unresolved fields remain visible. Detailed commands and review rules are in [SKILL.md](SKILL.md).

## patterns

| Pattern | Action |
| --- | --- |
| Preprint with a published version | Verify the same work and use its formal publication details |
| Conference paper stored as `@article` | Correct the type and use `booktitle` |
| Incorrect, abbreviated, or inconsistent publication names | Verify every journal and conference, including names outside the dictionary |
| Missing or inconsistent year, volume, issue, or pages | Check both present and absent values; distinguish assigned metadata from legitimate omissions |
| Incorrect publisher spelling or field | Verify publisher and organizer separately; do not interchange their roles |
| Incorrect or unprotected title case | Correct model names and protect tokens such as `{SAM}` and `{DINOv2}` |
| Duplicate keys or mismatched papers | Flag them for review before changing anything |

Built-in conventions cover ICML, ACL, EMNLP, MICCAI, IJCAI, ECCV, AAAI, IPMI, ICLR, ICCV, CVPR, ISBI, and NeurIPS. Other names are flagged for source verification. Findings, workshops, and proceedings parts are reviewed separately. Conventions are editable in [venue_rules.json](references/venue_rules.json).

## Full example

Request:

```text
$ref-check Standardize the ICML, CVPR, and ICCV names in refs.bib.
```

Example changes (selected fields):

```diff
 @inproceedings{blip2_icml2023,
-  booktitle={ICML},
+  booktitle={Proceedings of the International Conference on Machine Learning (ICML)},
 }

 @inproceedings{cvpr_example,
-  booktitle={CVPR},
+  booktitle={Proceedings of the IEEE/CVF Conference on Computer Vision and Pattern Recognition (CVPR)},
 }

 @inproceedings{iccv_example,
-  booktitle={Proceedings of the IEEE/CVF international conference on computer vision},
+  booktitle={Proceedings of the IEEE/CVF International Conference on Computer Vision (ICCV)},
 }
```

## License

This project is licensed under the [MIT License](LICENSE).
