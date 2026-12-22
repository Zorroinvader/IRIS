"""Helpers shared by the tests."""

import json
import os
import sys
from contextlib import asynccontextmanager
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from src.profile import ProfileStore, UserProfile
from src.server import call_tool
from src.utils import get_user_id

REPO = Path(__file__).resolve().parents[1]


async def call(name, **arguments):
    return (await call_tool(name, arguments))[0].text


async def call_json(name, **arguments):
    text = await call(name, **arguments)
    return json.loads(text[text.index("{"):])


async def save_profile(**fields):
    profile = UserProfile(id=get_user_id(), **fields)
    await ProfileStore().save(profile)
    return profile


@asynccontextmanager
async def server(data_dir, **env):
    """A real IRIS server process, spoken to over stdio like Claude does."""
    parameters = StdioServerParameters(
        command=sys.executable,
        args=["-m", "src.server"],
        cwd=str(REPO),
        env={**os.environ, "IRIS_DATA_DIR": str(data_dir), **env},
    )
    with open(os.devnull, "w") as quiet:
        async with stdio_client(parameters, errlog=quiet) as streams:
            async with ClientSession(*streams) as client:
                await client.initialize()
                yield client


async def ask(client, name, **arguments):
    result = await client.call_tool(name, arguments)
    return result.content[0].text
