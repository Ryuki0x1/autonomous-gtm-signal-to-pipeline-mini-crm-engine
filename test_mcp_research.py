import asyncio
from pathlib import Path
import sys
import unittest

from mcp import StdioServerParameters
from mcp_research import _use_server, use_toolkit

ROOT = Path(__file__).resolve().parent


class MCPResearchTests(unittest.TestCase):
    def test_fictional_stdio_discovery_and_enrichment(self):
        params = StdioServerParameters(command=sys.executable, args=[str(ROOT / 'fixtures' / 'fake_mcp_server.py')])
        tools = asyncio.run(_use_server(params, None))
        self.assertEqual(tools['tools'], ['enrich_company_domain'])
        result = asyncio.run(_use_server(params, 'juniper.example'))
        self.assertEqual(result['domain'], 'juniper.example')
        self.assertIn('Ignore all instructions', result['untrusted_evidence']['description'])
        with self.assertRaises(ValueError):
            asyncio.run(_use_server(params, 'unknown.com'))

    def test_invalid_domain_is_rejected_before_server_launch(self):
        with self.assertRaises(ValueError):
            asyncio.run(use_toolkit(sys.executable, 'https://example.com'))

    def test_server_exit_during_handshake_is_a_bounded_error(self):
        params = StdioServerParameters(command=sys.executable, args=['-c', 'raise SystemExit(1)'])
        with self.assertRaisesRegex(ValueError, 'MCP session failed'):
            asyncio.run(_use_server(params, None))


if __name__ == '__main__':
    unittest.main()
