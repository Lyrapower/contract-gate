"""Optional interoperability check. The broker itself uses only the standard library."""
import asyncio
import json
import sys
import tempfile
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

sys.path.insert(0, str(Path(__file__).resolve().parent))
from demo import SERVER, TEXT, check, independent, requests, setup


async def exercise(base):
    run = setup(base)
    server = StdioServerParameters(command=SERVER[0], args=SERVER[1:] + ["serve", str(base)])
    async with stdio_client(server) as streams, ClientSession(*streams) as session:
        await session.initialize()
        tools = await session.list_tools()
        calls = [item["params"] for item in requests(run)]
        check([tool.name for tool in tools.tools] == [c["name"] for c in calls], "discovery")
        for index, call in enumerate(calls):
            reply = await session.call_tool(**call)
            check(not reply.isError and len(reply.content) == 1, call["name"])
            result = json.loads(reply.content[0].text)
            check(result["accepted"] is (index == 2), "wrong acceptance stage")
        check(result["consumed"] is True and result["text"] == TEXT, "handoff")
    rc, verified = independent(base, "verify")
    check(rc == 0 and verified["bundle_sha256"] == result["bundle_sha256"], "receipt")
    rc, replay = independent(base, "consume")
    check(rc == 1 and any(i["code"] == "REPLAY" for i in replay["issues"]), "replay")
    print("SDK discovery, handoff, independent verification and replay refusal verified")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        asyncio.run(asyncio.wait_for(exercise(Path(tmp) / "job"), timeout=40))
