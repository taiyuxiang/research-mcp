"""A full MCP conversation with invented shelf-label data. Run after installing the package."""

import asyncio
import hashlib
import json
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

URL = "https://example.org/study/labels"
QUOTE = "The median search time fell from 18 seconds to 12 seconds."
CLAIM = "the median search time fell from 18 seconds to 12 seconds."
LIMIT = "all participants tried the paper labels first."
ANSWER = (
    "In the [fictional study]("
    + URL
    + "), "
    + CLAIM
    + " The [methods]("
    + URL
    + ") explain the limitation: "
    + LIMIT
)


async def invoke(client, tool, **kwargs):
    response = await client.call_tool(tool, kwargs)
    if response.isError:
        raise RuntimeError("MCP transport error: " + tool)
    data = response.structuredContent or json.loads(response.content[0].text)
    if not data.get("paged"):
        return data
    ref = data["research_receipt"]["ref"]
    parts, start = [], 0
    while start is not None:
        result = await client.call_tool("research_page", {"ref": ref, "start": start})
        item = result.structuredContent or json.loads(result.content[0].text)
        if not item.get("ok"):
            raise RuntimeError("Page unavailable")
        parts.append(item["content"])
        start = item["next_start"]
    raw = "".join(parts)
    assert hashlib.sha256(raw.encode()).hexdigest() == item["sha256"]
    return json.loads(raw)


async def example():
    process = StdioServerParameters(command=sys.executable, args=["-I", "-B", "-m", "research_mcp", "--demo"])
    async with stdio_client(process) as (rx, tx), ClientSession(rx, tx) as client:
        await client.initialize()
        health = await invoke(client, "research_health")
        assert not health["online"] and health["profile"] == "demo"
        start = await invoke(
            client,
            "research_flow",
            action="start",
            payload={
                "want": "How did the median search time change?",
                "kind": "named",
                "asks": ["Was the order controlled?"],
            },
        )
        run = start["run"]
        hits = await invoke(client, "academic_search", sources="local", query="shelf labels")
        assert hits["result_count"] > 0
        source = await invoke(client, "read_url", url=URL)
        assert QUOTE in source["text"]
        note = await invoke(
            client,
            "research_flow",
            action="note",
            run=run,
            payload={
                "read": [
                    {
                        "url": URL,
                        "effect": "supports",
                        "says": "Search times decreased in this sequence.",
                        "quote": "Every participant used the paper labels first. … " + QUOTE,
                        "place": "pp. 1–2",
                        "limits": "The order of exposure was fixed.",
                    }
                ],
                "answer": "The median fell. The difference need not be an effect of label design.",
                "moved": True,
            },
        )
        assert note["ok"] and not note.get("not_saved")
        result = await invoke(
            client,
            "research_flow",
            action="finish",
            run=run,
            payload={
                "text": ANSWER,
                "main_answer": CLAIM,
                "coverage": {"Q1": LIMIT},
                "load": [{"claim": CLAIM, "rests_on": [URL]}, {"claim": LIMIT, "rests_on": [URL]}],
            },
        )
        if not result.get("deliverable"):
            raise RuntimeError(str(result.get("fix") or result.get("remaining") or result.get("reason")))
        delivered = await invoke(client, "research_flow", action="show", run=run, payload={"step": "direct"})
        assert delivered["exact_reply"] == ANSWER
        assert delivered["exact_reply_sha256"] == hashlib.sha256(ANSWER.encode()).hexdigest()
        print("Offline example / fictional data")
        print(delivered["exact_reply"])


if __name__ == "__main__":
    asyncio.run(example())
