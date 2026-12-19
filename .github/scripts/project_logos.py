"""Find public brand assets from corroborated project identities, without a search API key."""

import http.client
import ipaddress
import json
import os
import re
import socket
import ssl
import subprocess
import urllib.request
from functools import cache
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlsplit, urlunsplit

TOKEN = os.environ.pop("GH_TOKEN", "")
SEARCH_LIMIT = 18
NETWORKS = {
    "Solana",
    "Sui",
    "Aptos",
    "NEAR",
    "Ethereum",
    "Substrate",
    "Cosmos SDK",
    "CosmWasm",
    "Blast",
    "Movement",
    "Starknet",
    "Base",
    "Arbitrum",
    "Avalanche",
    "Polkadot",
    "Polygon",
    "Stellar",
    "EVM",
    "Optimism",
    "BSC",
    "TON",
    "Soroban",
}
SUFFIXES = {
    "labs",
    "lab",
    "protocol",
    "blockchain",
    "network",
    "chain",
    "foundation",
    "finance",
    "dao",
    "sol",
    "xyz",
    "io",
    "web3",
    "exchange",
    "tech",
    "official",
    "defi",
}
EXCLUDED = {
    "anonymous",
    "private",
    "confidential",
    "client",
    "github",
    "monethic",
    "unknown",
    "audit",
    "report",
    "blockchain",
    "project",
    "webapp",
    "example",
    "application",
    "token",
    "undisclosed",
}
NETWORK_FAILURES = (OSError, ValueError, http.client.HTTPException, subprocess.SubprocessError)


def key(value):
    return re.sub("[^a-z0-9]", "", value.lower()) if isinstance(value, str) else ""


def names(path, text):
    title = re.sub(r"(?i)^.*?report\s*-\s*", "", Path(path).stem).split(" - ")[0]
    values = [title]
    client = re.search(r"(?i)prepared for\s*:\s*([^\n]{2,90})", text.split("\f", 1)[0][:1600])
    if client:
        values.append(
            re.sub(r"(?i)\s+(?:ltd|inc|llc|association|foundation|s\.r\.[oc])\.?\s*$", "", client[1])
        )
    return tuple(
        dict.fromkeys(
            k for k in map(key, values) if 4 <= len(k) <= 45 and k not in EXCLUDED and not k.isdigit()
        )
    )


def official_host(url, identities):
    """Only conventional public domains that spell the actual brand. No subdomain guesses."""
    if not isinstance(url, str) or len(url) > 512:
        return None
    try:
        location = urlsplit(url)
        host = location.netloc.lower().removeprefix("www.")
    except ValueError:
        return None
    if location.scheme != "https" or not re.fullmatch(
        r"[a-z0-9][a-z0-9-]{0,61}[a-z0-9]\.[a-z]{2,18}", host
    ):
        return None
    root, zone = host.split(".")
    if zone in {
        "local",
        "lan",
        "internal",
        "localhost",
        "onion",
        "test",
        "example",
        "invalid",
        "arpa",
        "home",
    }:
        return None
    return host if key(root) in identities or key(host) in identities else None


def portfolio_sites(markdown, identities, tags):
    found = set()
    for title, link, scope in re.findall(
        r"(?m)^\|\s*\[([^]\n]+)\]\((https://[^\s)]+)\)[^|\n]*\|([^|\n]+)", markdown
    ):
        host = official_host(link, identities)
        if (
            host
            and key(title) in identities
            and set(map(key, scope.split(","))).intersection(map(key, tags))
        ):
            found.add(host)
    return list(found) if len(found) == 1 else []


def directory(records, identities, tags):
    """Many product rows can represent a single brand. Do not equate unrelated bridges."""
    chains = NETWORKS.intersection(tags)
    sites, images = set(), []
    for row in records:
        if not isinstance(row, dict):
            continue
        name = key(row.get("name"))
        exact = name in identities
        if not exact and not any(
            name == n + s for n in identities for s in ("spot", "bridge", "perps", "perp", "amm", "chain")
        ):
            continue
        host = official_host(row.get("url"), identities)
        handle = key(row.get("twitter"))
        network = (row.get("chains") if isinstance(row.get("chains"), list) else []) + [row.get("chain")]
        desc = str(row.get("description", ""))[:800]
        matching = any(key(c) in set(map(key, chains)) for c in network) or any(
            re.search(
                r"\b(?:on|built (?:for|with)|using|powered by) (?:the )?" + re.escape(c) + r"\b", desc, re.I
            )
            for c in chains
        )
        if host and (matching or handle in identities):
            sites.add(host)
        logo = row.get("logo")
        if (
            exact
            and matching
            and isinstance(logo, str)
            and re.fullmatch(r"https://icons\.llamao\.fi/icons/protocols/[a-z0-9_-]{1,120}", logo)
        ):
            images.append(logo)
    if len(sites) > 1 or len(images) > 1:
        return [], []
    return list(sites), list(images)


@cache
def github(resource, query=""):
    args = ["gh", "api", "-X", "GET", resource]
    if query:
        args += ["-f", "q=" + query, "-F", "per_page=10"]
    env = dict(os.environ, GH_HOST="github.com", GH_PROMPT_DISABLED="1")
    if TOKEN:
        env["GH_TOKEN"] = TOKEN
    try:
        data = json.loads(subprocess.check_output(args, env=env, stderr=subprocess.DEVNULL, timeout=8))
        return data if isinstance(data, dict) else {}
    except NETWORK_FAILURES:
        return {}


@cache
def search(resource, query):
    # Bound the GitHub search quota for a whole batch. A miss can be retried tomorrow.
    if search.cache_info().misses > SEARCH_LIMIT:
        return []
    items = github("search/" + resource, query).get("items", [])
    return [item for item in items if isinstance(item, dict)] if isinstance(items, list) else []


def related(login, project, tags):
    return (
        isinstance(login, str)
        and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9-]{0,38}", login)
        and key(login).removeprefix(project) in {"", *SUFFIXES, *map(key, tags)}
        and key(login).startswith(project)
    )


def organization(profile, project, tags):
    login = profile.get("login")
    if profile.get("type") != "Organization" or not related(login, project, tags):
        return None
    if type(profile.get("id")) is not int or profile["id"] <= 0:
        return None
    blog = profile.get("blog")
    if not isinstance(blog, str) or not blog:
        return None
    domain = official_host(blog if "://" in blog else "https://" + blog, (project,))
    if not domain:
        return None
    description = str(profile.get("description", ""))
    tagged = any(re.search(r"\b" + re.escape(tag) + r"\b", description, re.I) for tag in tags)
    named = key(profile.get("name")) in {project, key(login)}
    if not (
        profile.get("is_verified") is True or (named and (tagged or key(login) in {project, key(domain)}))
    ):
        return None
    return domain, profile["id"]


def github_candidates(project, tags):
    # Search by brand (including Labs, Protocol and Blockchain suffixes), then
    # by brand and ecosystem. Only a corroborated organization's own site counts.
    qualifiers = sorted(NETWORKS.intersection(tags))
    words = qualifiers[:1] + ["labs", "blockchain"] if qualifiers else list(tags[:1])
    queries = [("users", project + " in:login type:org")]
    queries += [
        ("repositories", f'"{project}" {word} in:name,description,topics fork:false') for word in words
    ]
    seen = set()
    for resource, query in queries:
        matches = set()
        for row in search(resource, query):
            account = row if resource == "users" else row.get("owner")
            login = account.get("login") if isinstance(account, dict) else ""
            if not related(login, project, tags) or login in seen or len(seen) >= 5:
                continue
            seen.add(login)
            profile = github("orgs/" + login)
            if info := organization(profile, project, tags):
                matches.add(info)
        if matches:
            return next(iter(matches)) if len(matches) == 1 else None
    return None


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


@cache
def coins(project):
    if not re.fullmatch(r"[a-z0-9]{4,45}", project):
        return []
    url = "https://api.coinpaprika.com/v1/search/?c=currencies&limit=8&q=" + project
    try:
        with urllib.request.build_opener(NoRedirect).open(url, timeout=6) as reply:
            result = json.loads(reply.read(128 * 1024))
            rows = result.get("currencies") if isinstance(result, dict) else []
            return rows if isinstance(rows, list) else []
    except NETWORK_FAILURES:
        return []


def token_icon(project, text, tags):
    # The mint/contract stays local. A shared ticker alone is not evidence.
    types = set()
    if "Solana" in tags:
        types.add("SPL")
    if set(tags).intersection({"Ethereum", "EVM", "ERC-20"}):
        types.add("ERC20")
    if not types or not re.search(r"\b(?:[1-9A-HJ-NP-Za-km-z]{32,44}|0x[0-9a-fA-F]{40})\b", text):
        return None
    matches = set()
    for row in coins(project):
        if not isinstance(row, dict) or key(row.get("name")) != project:
            continue
        slug = row.get("id")
        if not isinstance(slug, str) or not re.fullmatch(r"[a-z0-9-]{3,110}", slug):
            continue
        addresses = row.get("contract_address")
        for contract in addresses if isinstance(addresses, list) else []:
            if not isinstance(contract, dict) or contract.get("type") not in types:
                continue
            address = contract.get("address")
            if not isinstance(address, str):
                continue
            evm = contract["type"] == "ERC20"
            pattern = r"0x[0-9a-fA-F]{40}" if evm else r"[1-9A-HJ-NP-Za-km-z]{32,44}"
            if re.fullmatch(pattern, address) and re.search(
                r"\b" + address + r"\b", text, re.I if evm else 0
            ):
                matches.add("https://static.coinpaprika.com/coin/" + slug + "/logo.png")
    return next(iter(matches)) if len(matches) == 1 else None


def public_ip(address):
    ip = ipaddress.IPv4Address(address)
    return ip.is_global and not ip.is_multicast and not ip.is_reserved and address != "168.63.129.16"


class ProjectHTTPS(http.client.HTTPSConnection):
    """Pin one verified public IPv4 address and retain normal TLS hostname checks."""

    def connect(self):
        records = socket.getaddrinfo(self.host, 443, socket.AF_INET, socket.SOCK_STREAM)
        if not records or not all(public_ip(row[4][0]) for row in records):
            raise ValueError("Non-public destination")
        with socket.create_connection((records[0][4][0], 443), timeout=5) as raw:
            self.sock = ssl.create_default_context().wrap_socket(raw, server_hostname=self.host)


class Homepage(HTMLParser):
    def __init__(self):
        super().__init__()
        self.titles = []
        self.in_title = False
        self.links = []

    def handle_starttag(self, tag, attrs):
        values = {k: v or "" for k, v in attrs}
        if tag == "title":
            self.in_title = True
        if tag == "meta" and values.get("property") in {"og:title", "og:site_name"}:
            self.titles.append(values.get("content", ""))
        rel = values.get("rel", "").lower().split()
        if tag == "link" and {"icon", "apple-touch-icon"}.intersection(rel):
            self.links.append(values.get("href", ""))

    def handle_endtag(self, tag):
        if tag == "title":
            self.in_title = False

    def handle_data(self, data):
        if self.in_title:
            self.titles.append(data)


def icons(body, host, identities):
    page = Homepage()
    page.feed(body.decode("utf-8", "replace").split("</head>", 1)[0])
    labels = {key(re.split(r"\s+[|:–—-]\s+|\s*[|:]\s*", title)[0]) for title in page.titles}
    # Split brands like "Blue Exchange" can use blue.exchange and title "Blue".
    allowed = set(identities)
    root = host.removeprefix("www.").split(".")[0]
    if key(host.removeprefix("www.")) in identities and len(key(root)) >= 4:
        allowed.add(key(root))
    if not labels.intersection(allowed):
        return []
    choices = []
    for link in page.links[:16]:
        try:
            target = urlsplit(urljoin("https://" + host + "/", link))
        except ValueError:
            continue
        if target.scheme != "https" or target.netloc.lower() != host:
            continue
        path = urlunsplit(("", "", target.path, target.query, ""))
        if (
            len(path) < 350
            and path.isascii()
            and not re.search(r"[\s\\\x00-\x1f]", path)
            and re.fullmatch(r"/[A-Za-z0-9._/-]+\.(png|webp|ico|jpe?g)", target.path, re.I)
        ):
            choices.append(path)
    return sorted(dict.fromkeys(choices), key=lambda path: ".ico" in path.lower())[:3]


def read_site(host, path, limit):
    conn = ProjectHTTPS(host, timeout=5)
    try:
        conn.request(
            "GET", path, headers={"User-Agent": "Monethic-Public-Reports/1.0 (+https://monethic.io)"}
        )
        reply = conn.getresponse()
        if reply.status != 200:
            raise ValueError("Unusable site response")
        if path == "/":
            return reply.read(limit)
        content = reply.read(limit + 1)
        if len(content) > limit:
            raise ValueError("Image too large")
        return content
    finally:
        conn.close()


def site_icon(domain, identities, convert):
    # Only use a name-matched domain from an independent publisher. No redirects,
    # credentials, SVG, remote scripts or third-party assets are followed.
    if official_host("https://" + domain, identities) != domain:
        return None
    for host in (domain, "www." + domain):
        try:
            paths = icons(read_site(host, "/", 256 * 1024), host, identities)
        except NETWORK_FAILURES:
            continue
        for path in paths:
            try:
                return convert(read_site(host, path, 1024 * 1024))
            except NETWORK_FAILURES:
                continue
    return None
