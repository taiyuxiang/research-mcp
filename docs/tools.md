# RESEARCH Public · 19 tools

[Home](../README.md) · [中文说明](../README.zh-CN.md) · [Privacy](../PRIVACY.md)

All methods return dictionaries. Check `ok`, provider-level completeness and the evidence level, not just whether a call returned. Tool descriptions can be inspected with MCP `tools/list`. Timeouts, inaccessible material and missing credentials are not negative evidence.

## Research workflow

Call **research_flow** with `action`, the `run` returned by start, and a `payload` object. Begin with `help` for the version and action contract. A running instance has a single active research context. Start separate processes for independent clients; a caller cannot supply a host session ID.

1. **start** — `want` states the question. The default `kind: "open"` also needs `overturn` and `words: {"en": [...], "zh": [...]}` for plain-language queries. Use `named` for a named work or `fact` for a single check. Optional `asks` receive Q numbers. No query is sent by starting a run.
2. Explicitly call search and reading tools. **look** shows the relation between ordinary, learned and targeted queries, including unsuccessful routes. The server observes only its own calls, not independent browser searches. Use `compact: true` for a short list.
3. **note** — each `read` item specifies an observed source `id` or `url`, `effect` (supports / against / changes / adds / none), `says`, `quote`, `place` and any limitations. Separate quotations with an ellipsis. Inspect `not_saved`, `quote_not_found`, corrections and missing pages. A quote check does not prove that a paraphrase is sound.
4. Record `answer`, `moved` and any `gaps`. Track major findings and arithmetic as `highlights` and `calculations`, each with result, basis and impact. For open research, look for counterevidence. Successive evidence rounds without a change can settle the answer. Use `stop_early` only with a substantive reason. Outside review is never inferred from private transcripts.
5. **show** with `step:"write_from"` returns findings, questions and unresolved obligations. **update** invalidates an earlier answer when there is new input. It takes no transcript. In the next note supply the returned version in `input_review` with an action and targets, for example `{"version":"…","action":"added","targets":["Q2"]}` alongside the new question in `asks`. **redo** starts a branch from question, words, memory, read or answer. Use `start(after=...)` for a continuation.
6. **finish** accepts `text`, a literal `main_answer` from the visible answer, the decisive `load` steps (claim, rests_on, needs, why), and `coverage` for registered questions/findings. Cite with Markdown links next to the relevant claim. Independent evidence edits or an altered source require rechecking. Check `fix`, `remaining` and `remind`. A partial status can accompany an explicit unresolved gap. Read only the current `exact_reply` when `deliverable` is true. **show** with `step:"direct"` retrieves it; `step:"reply"` compares supplied text. **delivery_check** cannot observe client display.

[The end-to-end demo](../examples/walkthrough.py) includes a valid note, a two-step answer and a check of its SHA-256 digest.

## Discovery, reading and archive

| Tool | Operation |
| --- | --- |
| academic_search | `query`, optional `sources`, `max_results`, `year_from`, `abstract_chars`. Auto selects local or Crossref; all selects OpenAlex and Europe PMC. Also supports PubMed and arXiv. |
| find_fulltext | List possible locations for a query or known identifier; a candidate is not a verified original. |
| oa_lookup | Local DOC ID, DOI, arXiv, PubMed, PMC, OpenAlex, registry or drug-label lookup. A DOI normally returns metadata; an abstract is not a full paper. |
| read_url | Read approved HTTPS material, optionally matching terms, selecting a page range or refreshing. Protected and login pages are not followed through an account. |
| research_library | Search current approved documents. Use `collection:"body"`, `mode:"all"`, `"any"` or `"phrase"`. |
| research_document | Read a document by ID; page numbers start at one. A nearest-passage suggestion with `matched:false` is not a match. |
| research_archive | Register, list status, set a purpose, collect, retry or reconcile a known record. No scans of user directories. |
| research_collect | Resume a registered record or explicitly acquire a public copy. A DOI can trigger an exact Europe PMC follow-up for public full text. |
| download_fulltext | Extract and optionally persist an original. PDF, text and HTML are different types. Inspect `saved` and `file_verified_now`. |
| research_delivery | Begin a ticket, confirm distinct archive PDF filenames after human identity checks, or get status. No file transfer to another party. |
| research_refresh | Recheck saved file digests. For metadata refresh, provide specific identifiers. No periodic work. |
| research_batch | Flat items `{"id":"a","op":"read_url","url":"…"}`, up to 20 read/search operations. Modes first / complete. |
| research_job | Continue a pending batch with its original job_id. No resubmission. |
| research_cancel | Retain completed items while cancelling pending work. Already issued HTTPS requests cannot be recalled. |
| research_page | Follow `research_receipt.ref` from a large result with `start` and optional `path`. Concatenate `content` until next_start is null; check `sha256` and `encoding`. |
| research_usage | Per-instance counts, no billing access, no history mining. |
| research_health | Capabilities, mode, version and document count. |
| research_proof | Typed Int, Nat or Bool formulas; optional domain models. Pass both trusted Z3 and Lean executable paths at startup. |

## Catalog

A local catalog is a JSON array. Each item must be explicitly marked shareable, with a public citation URL and title. Only provide material cleared for the attached client. The server does not dereference a file path in the data. A complete body is supplied as an ordered array of page strings. An abstract-only item uses `level: "abstract"` and `abstract`.

```json
[
  {
    "share": true,
    "title": "A fictional catalog record",
    "url": "https://example.org/fictional-study",
    "level": "body",
    "pages": ["The example has two pages.", "The second page describes its limits."]
  }
]
```

## Offline import

For an explicitly approved text PDF, the operator can run this local command. Replace the three arguments with the absolute archive directory, an appropriate public citation URL and the absolute path to the PDF. This operation is unavailable through MCP path arguments.

```sh
python -I -B -m research_mcp.ingest --workspace ARCHIVE --source-url PUBLIC_HTTPS_URL --pdf PDF_FILE
```

The original remains in place. The archive stores a copy by digest. Verify title, edition, authors, page count and reading quality yourself. An import records the supplied provenance, not a live HTTP check. To open the archive in a subsequent process, launch with `--workspace ARCHIVE`.

## Proof

Example arguments for a small integer check:

```json
{"variables":{"x":["Int","number of boxes"]},"premises":["x > 4"],"goal":"x >= 5"}
```

The tool tests the stated premises and goal, not their empirical truth. No executables are installed or discovered automatically. Missing solvers return `proof_tools_unavailable`. A failed Lean check is not a verified proof.
