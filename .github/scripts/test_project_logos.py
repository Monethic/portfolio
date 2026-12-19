"""Synthetic tests. No network access or live project identities required."""

import unittest
from unittest.mock import patch

import project_logos as logos


class LogoTest(unittest.TestCase):
    def test_project_and_client_only(self):
        path = "audit-reports/Smart Contract Audit Report - Blue Whale Token - v2.pdf"
        text = "Prepared for:\nBlue Whale Association\nDate:\n2026\fPrepared for: Unrelated"
        self.assertEqual(logos.names(path, text), ("bluewhaletoken", "bluewhale"))
        self.assertEqual(logos.names("audit-reports/Anonymous.pdf", ""), ())

    def test_portfolio_links_need_identity_and_scope(self):
        data = """| [Blue Whale](https://blue.whale/) - test | Solana, Rust | Report |
| [Blue Whale](https://example.com/) | Solana | Report |
| [Blue Whale](https://bluewhale.org/) | Java, Active Directory | Report |
| [Blue Whale Labs](https://bluewhale.xyz/) | Solana | Report |"""
        self.assertEqual(logos.portfolio_sites(data, ("bluewhale",), ["Solana"]), ["blue.whale"])

    def test_directory_product_requires_independent_signals(self):
        row = dict(
            name="Blue Exchange Perps",
            chains=[],
            twitter="BlueExchange",
            url="https://www.blue.exchange/",
            logo="https://icons.llamao.fi/icons/protocols/blue-exchange-perps",
        )
        self.assertEqual(logos.directory([row], ("blueexchange",), ["Aptos"]), (["blue.exchange"], []))
        other = dict(
            row, name="Blue Exchange", chains=[], url="", twitter="", description="DEX built on Aptos."
        )
        self.assertEqual(logos.directory([other], ("blueexchange",), ["Aptos"]), ([], [row["logo"]]))
        self.assertEqual(logos.directory([other], ("blueexchange",), ["Solana"]), ([], []))
        self.assertEqual(
            logos.directory([row, dict(row, url="https://blueexchange.io")], ("blueexchange",), ["Aptos"]),
            ([], []),
        )
        self.assertEqual(logos.directory([row], ("blue",), ["Aptos"]), ([], []))

    def test_github_name_tags_and_conflicts(self):
        queries = []
        org = dict(
            login="bluewhale-labs",
            name="Blue Whale",
            blog="https://bluewhale.xyz",
            description="Solana blockchain labs",
            type="Organization",
            id=123,
        )

        def search(resource, query):
            queries.append(query)
            if resource == "users":
                return [{"login": "bluewhale-labs"}, {"login": "bluewhale-scam"}]
            return []

        with patch.object(logos, "search", search), patch.object(logos, "github", return_value=org):
            self.assertEqual(logos.github_candidates("bluewhale", ["Solana"]), ("bluewhale.xyz", 123))
        self.assertTrue(any("bluewhale" in query for query in queries))
        self.assertIsNone(
            logos.organization(dict(org, login="bluewhale-unrelated"), "bluewhale", ["Solana"])
        )
        self.assertIsNone(logos.organization(dict(org, type="User"), "bluewhale", ["Solana"]))
        self.assertIsNone(logos.organization(dict(org, blog="https://fake.org"), "bluewhale", ["Solana"]))
        with (
            patch.object(logos, "search", side_effect=search),
            patch.object(logos, "github", return_value={}),
        ):
            logos.github_candidates("bluewhale", ["Solana"])
        self.assertTrue(any("Solana" in query for query in queries))
        self.assertTrue(any("blockchain" in query for query in queries))
        self.assertTrue(any("labs" in query for query in queries))

    def test_token_requires_exact_public_address_and_chain(self):
        mint = "AbC123XYZ" * 4
        row = dict(name="Sailcoin", id="sl-sailcoin", contract_address=[{"type": "SPL", "address": mint}])
        with patch.object(logos, "coins", return_value=[row]):
            self.assertEqual(
                logos.token_icon("sailcoin", "Mint: " + mint, ["Solana"]),
                "https://static.coinpaprika.com/coin/sl-sailcoin/logo.png",
            )
            self.assertIsNone(logos.token_icon("sailcoin", "Mint: " + mint.lower(), ["Solana"]))
            self.assertIsNone(logos.token_icon("sailcoin", mint, ["Ethereum"]))
            self.assertIsNone(logos.token_icon("sail", mint, ["Solana"]))

    def test_host_and_local_icon_restrictions(self):
        for url in [
            "https://bluewhale.xyz@evil.io",
            "http://bluewhale.xyz",
            "https://127.0.0.1",
            "https://bluewhale.xyz:9090",
            "https://bluewhale.io.example.org",
            "https://bluewhale.local",
        ]:
            self.assertIsNone(logos.official_host(url, ("bluewhale",)))
        for ip in [
            "127.0.0.1",
            "0.0.0.0",
            "10.1.1.1",
            "169.254.169.254",
            "168.63.129.16",
            "224.0.0.1",
            "192.0.2.1",
            "100.64.0.1",
        ]:
            self.assertFalse(logos.public_ip(ip))
        self.assertTrue(logos.public_ip("1.1.1.1"))
        html = b"""<head><title>Blue Whale | exchange</title>
<link rel="icon" href="/favicon.ico"><link rel="icon" href="/actual.png?v=2">
<link rel="icon" href="//other.org/stolen.png"><link rel="icon" href="data:text/html;base64,QQ">
<link rel="icon" href="https://bad@bluewhale.xyz/fake.png"></head>"""
        self.assertEqual(
            logos.icons(html, "bluewhale.xyz", ("bluewhale",)), ["/actual.png?v=2", "/favicon.ico"]
        )
        self.assertEqual(logos.icons(html, "bluewhale.xyz", ("unrelated",)), [])


if __name__ == "__main__":
    unittest.main()
