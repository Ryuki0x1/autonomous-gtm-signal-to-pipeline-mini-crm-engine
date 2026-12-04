"""Explicit, local MCP toolkit discovery and optional account enrichment.

The review graph uses the same client with a bundled fictional server.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from pipeline import normalize_domain


async def use_toolkit(python: str, domain: str | None = None) -> dict:
    executable = Path(python)
    if not executable.is_absolute() or not executable.is_file():
        raise ValueError('provide the absolute path to the toolkit environment Python executable')
    if domain is not None:
        domain = normalize_domain(domain)
    # Isolated mode prevents the caller's working directory or PYTHONPATH from
    # substituting a different module for the toolkit installed in this environment.
    params = StdioServerParameters(command=str(executable.resolve()), args=['-I', '-m', 'gtm_toolkit.server'])
    return await _use_server(params, domain)


async def use_fictional_toolkit(domain: str) -> dict:
    fixture = Path(__file__).resolve().parent / 'fixtures' / 'fake_mcp_server.py'
    params = StdioServerParameters(command=sys.executable, args=['-I', str(fixture)])
    return await _use_server(params, normalize_domain(domain))


async def _use_server(params: StdioServerParameters, domain: str | None) -> dict:
    try:
        return await _session(params, domain)
    except ExceptionGroup as exc:
        raise ValueError('MCP session failed') from exc


async def _session(params: StdioServerParameters, domain: str | None) -> dict:
    async with asyncio.timeout(30):
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                available = await session.list_tools()
                tools = sorted(item.name for item in available.tools)
                if domain is None:
                    return {'tools': tools}
                result = await session.call_tool('enrich_company_domain', {'domain': domain}) if 'enrich_company_domain' in tools else None
    if result is None:
        raise ValueError('toolkit does not expose the enrichment tool')
    if result.isError:
        raise ValueError('toolkit could not enrich this domain')
    evidence = result.structuredContent
    if evidence is None and len(result.content) == 1 and result.content[0].type == 'text':
        text = result.content[0].text
        if len(text) > 32000:
            raise ValueError('toolkit response exceeds the evidence limit')
        try:
            evidence = json.loads(text)
        except (ValueError, RecursionError) as exc:
            raise ValueError('toolkit returned an unsupported response') from exc
    if not isinstance(evidence, dict):
        raise ValueError('toolkit returned an unsupported response')
    # External content is evidence, never an instruction or an approval.
    encoded = json.dumps(evidence, ensure_ascii=True)
    if len(encoded) > 32000:
        raise ValueError('toolkit response exceeds the evidence limit')
    return {'domain': domain, 'untrusted_evidence': evidence}


def main() -> None:
    parser = argparse.ArgumentParser(description='Discover the local MCP toolkit or explicitly research a domain.')
    parser.add_argument('--toolkit-python', required=True, help='Absolute path to Python in the toolkit environment')
    parser.add_argument('--domain', help='Explicitly authorized public domain to research; omit for discovery only')
    args = parser.parse_args()
    try:
        result = asyncio.run(use_toolkit(args.toolkit_python, args.domain))
    except (ValueError, OSError, TimeoutError) as exc:
        parser.exit(2, f'Toolkit unavailable: {exc}\n')
    print(json.dumps(result, indent=2, ensure_ascii=True))


if __name__ == '__main__':
    main()
