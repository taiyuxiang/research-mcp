# RESEARCH MCP · Public 7.9.1

[简体中文](README.zh-CN.md) · [Tool guide](docs/tools.md) · [What leaves the machine](PRIVACY.md) · [Offline walkthrough](examples/walkthrough.py)

A local **stdio** server that connects a research question to the sources actually opened, the passages used, and the final claims. A search hit is not a reading. A matching quote is not proof of the interpretation. The final response carries a digest, not a claim that a chat client displayed it.

This distribution ports the 7.9.1 evidence engine and its protocol 14 workflow. It uses its own tool events instead of reading a client's chat history. The public server has 19 tools, no bundled account, no browser integration and no background crawler. It starts **offline, empty and in memory**.

## Start with a worked example

Use a clean Python 3.11+ environment. From the extracted source directory:

```sh
python -m venv .venv
# Activate it, then:
python -m pip install .
python -I -B -m research_mcp --check
python -I -B -m research_mcp --demo --check
python examples/walkthrough.py
```

Alternatively install the supplied wheel with `python -m pip install research_mcp_public-7.9.1-py3-none-any.whl`. Installation may download Python dependencies. The walkthrough itself uses fictional data and works offline.

In the demonstration, a change in shelf labels coincides with a lower median search time. Everyone used the paper version first. The example registers both observations and checks the conclusion against the actual pages. It does not attribute the improvement to the label alone.

## Connect a client

Use the absolute path to the Python executable **in the environment where the package was installed**. For example, a client accepting JSON stdio configuration can use this template:

```json
{
  "mcpServers": {
    "research-public": {
      "command": "python",
      "args": ["-I", "-B", "-m", "research_mcp", "--demo"]
    }
  }
}
```

For TOML settings see [the example](examples/client.toml). The console entry point is `research-mcp-public`. Do not use `--check` in a live MCP registration: it prints capabilities and exits.

| Launch option | Available data | External requests |
| --- | --- | --- |
| No options | Empty in-memory archive | None |
| `--demo` | Four invented records | None |
| `--catalog PATH` | One [explicitly shareable JSON catalog](docs/tools.md#catalog) | None |
| `--workspace DIR` | A dedicated, persistent archive | None |
| `--online` | Public academic catalogs and selected open document hosts | Only explicit operations |
| `--online --workspace DIR` | The above plus persistent records and selected originals | Only explicit operations |

Network access never becomes enabled by a tool call. Online access to additional public sites requires one `--allow-host DOMAIN` per exact host. No browser logins, custom authorization headers or automatic proxy selection. Do not expose this single-user process as a shared service.

## What is retained

- Search: Crossref, OpenAlex, Europe PMC, PubMed and arXiv; provider-level completion and cross-source duplicate detection.
- Reading: public HTML, XML, text and text-based PDF; page and excerpt matching; local archive records, integrity checks, batch progress, continuation and cancellation.
- Research: plain-language and targeted search routes, source IDs, claims and quotations, counterevidence, calculations, answer revisions, unresolved questions, coverage, citation layout and the final reply digest.
- Reasoning: optional typed formulas with Z3 and Lean. The operator supplies both executables; tool input cannot choose a binary or submit a raw program.

Read [the privacy boundaries](PRIVACY.md) before enabling network access, persistent files, or proof tools. No source in this project should be taken as a license to redistribute papers.

## Verify the installation

```sh
python -B -m unittest discover -s tests -v
python examples/walkthrough.py
```

The tests include a simulated publisher on loopback, independent stdio processes, document corruption and stale-answer checks. They do not require a live publisher or a personal profile. For a protocol walkthrough and return fields, see [tools.md](docs/tools.md).
