# /// script
# requires-python = ">=3.11"
# dependencies = ["pillow>=10"]
# ///
"""Enrich the public report catalog. Never publish PDF text or arbitrary URLs."""
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import unicodedata
import urllib.error
import urllib.request
from functools import cache
from pathlib import Path
from urllib.parse import urlsplit

from PIL import Image, UnidentifiedImageError

import project_logos as discovery

VERSION = 1

EXTENSIONS = {
    "Solidity": "sol", "Rust": "rs", "Move": "move", "Go": "go", "TypeScript": "tsx?",
    "JavaScript": "jsx?|mjs|cjs", "Python": "py", "Vyper": "vy", "Cairo": "cairo",
    "Kotlin": "kt|kts", "Swift": "swift", "Java": "java", "C#": "cs", "C++": "cpp|hpp",
    "C": "c", "PHP": "php", "Ruby": "rb", "Dart": "dart", "Scala": "scala",
    "Haskell": "hs", "Zig": "zig", "Noir": "nr", "Circom": "circom", "FunC": "fc",
    "Tact": "tact", "Clarity": "clar", "Cadence": "cdc",
}
TECHNOLOGIES = {
    "EVM": r"EVM|Ethereum Virtual Machine", "ERC-20": r"ERC[ -]?20", "ERC-721": r"ERC[ -]?721",
    "ERC-1155": r"ERC[ -]?1155", "Substrate": r"Substrate|Polkadot SDK", "Cosmos SDK": r"Cosmos[ -]SDK",
    "CosmWasm": r"CosmWasm", "Solana": r"Solana", "SPL": r"SPL[ -]Tokens?", "NEAR": r"NEAR (?:protocol|contracts?|blockchain)",
    "Movement": r"Movement (?:Labs|Network|chain)", "Aptos": r"Aptos", "Sui": r"Sui",
    "Stellar": r"Stellar", "Soroban": r"Soroban", "Starknet": r"Starknet", "TON": r"TON blockchain|The Open Network",
    "Ethereum": r"Ethereum (?:mainnet|network|blockchain)", "Base": r"Base (?:mainnet|network|chain)",
    "BSC": r"BNB Smart Chain|Binance Smart Chain", "Arbitrum": r"Arbitrum", "Optimism": r"Optimism (?:network|rollup)", "Polygon": r"Polygon (?:PoS|network|zkEVM)",
    "Avalanche": r"Avalanche", "Blast": r"Blast (?:network|mainnet)", "Polkadot": r"Polkadot",
    "React": r"React(?:\.js)?", "Next.js": r"Next\.js", "Node.js": r"Node\.js", "Vue.js": r"Vue(?:\.js)?",
    "Angular": r"Angular", "Django": r"Django", "FastAPI": r"FastAPI", "Spring Boot": r"Spring Boot",
    "GraphQL": r"GraphQL", "API": r"(?:REST(?:ful)? )?APIs?", "gRPC": r"gRPC", "Web": r"web (?:apps?|applications?|dashboard|frontend)",
    "Android": r"Android", "iOS": r"iOS", "Flutter": r"Flutter", "React Native": r"React Native",
    "AWS": r"AWS|Amazon Web Services", "Azure": r"Azure", "GCP": r"GCP|Google Cloud",
    "Kubernetes": r"Kubernetes|K8s", "Docker": r"Docker", "Terraform": r"Terraform",
    "Active Directory": r"Active Directory", "Entra ID": r"Entra ID", "Linux": r"Linux",
    "LLM": r"LLMs?|large language models?", "RAG": r"RAG|retrieval[ -]augmented generation",
    "LangChain": r"LangChain", "PyTorch": r"PyTorch", "TensorFlow": r"TensorFlow",
}
HEADINGS = {
    "project": r"about (?:the )?(?:project|client)|project overview|system overview",
    "scope": r"scope(?: of (?:work|the audit|the assessment))?|scoping details|(?:audit|assessment|review|engagement) scope|in scope|technology stack|technologies|tech stack|targets",
    "skip": r"about (?:the )?(?:auditors?|team|monethic)|team|our team|audit team|disclaimer|table of contents|out of scope|exclusions|methodology|references|bibliography|timeframe|appendix",
    "body": r"technical summary|technical findings|findings|audit results|vulnerabilities summary|executive summary|assessment results",
}


def clean(text):
    return unicodedata.normalize("NFKC", text).replace("\u200b", "").replace("\xad", "")


def sections(text):
    buckets = {key: [] for key in HEADINGS}
    mode = "body"
    for line in clean(text).splitlines():
        line = " ".join(line.split())
        heading = re.sub(r"^(?:\d+[.)]?\s+|#+\s*)", "", line).rstrip(":")
        if not line or "...." in line:
            continue
        if re.match(r"(?i)^(?:scope|tech(?:nology)? stack|technologies|platform|network|framework|languages?|programming languages?):\s*\S", line):
            buckets["scope"].append(line)
            continue
        key = next((k for k, pattern in HEADINGS.items() if len(heading) < 60 and re.fullmatch(pattern, heading, re.I)), None)
        if key:
            mode = key
        elif not re.search(r"\b(?:out of scope|not (?:tested|assessed|covered)|excluded from)\b", line, re.I):
            buckets[mode].append(line)
    return {key: "\n".join(lines) for key, lines in buckets.items()}


def classify(text):
    parts = sections(text)
    scope, about = parts["scope"], parts["project"]
    evidence = "\n".join([scope, about, parts["body"]])
    # Filenames and imports can also occur in technical sections. Descriptions,
    # references, CVs and comparisons alone must not add language filters.
    files = re.sub(r"(?:https?://|www\.|(?:src|href)=[\x22']?)\S+|\b(?:Node|Vue|Next|React|Express|Nuxt)\.js\b", "", evidence, flags=re.I)
    declared = scope + "\n" + "\n".join(re.findall(
        r"(?i)(?:written in|implemented in|built (?:with|using|on)|developed in|tech(?:nology)? stack:|languages?:)[^\n.]{1,140}",
        about + "\n" + parts["body"]))
    languages = []
    for name, ext in EXTENSIONS.items():
        filename = re.search(r"(?<![\w.])[\w-]+\.(?:" + ext + r")(?=$|[\s:),;#\]'\x22])", files)
        named = re.search(r"(?<![\w])" + re.escape(name) + r"(?![\w])", declared,
                          0 if name in {"Move", "Go", "C", "C++", "C#", "Noir"} else re.I)
        if filename or named:
            languages.append(name)
    tech = {name for name, pattern in TECHNOLOGIES.items() if re.search(r"\b(?:"+pattern+r")\b", scope, re.I)}
    # Framework-specific signatures have priority over passing ecosystem mentions.
    signatures = {
        "Substrate": r"frame_support::|pallets/[\w-]+/src/|(?:built on|using) Substrate",
        "Cosmos SDK": r"github\.com/cosmos/cosmos-sdk|cosmossdk\.io/",
        "CosmWasm": r"cosmwasm_std::", "NEAR": r"near_sdk::|near-sdk-rs",
        "Solana": r"solana_program::|anchor_lang::|Solana[- ](?:token|program|based|blockchain)",
        "Stellar": r"soroban_sdk::", "Soroban": r"soroban_sdk::",
        "React": r"from ['\x22]react['\x22]|\bReact (?:component|hook|application)|React\.",
        "Blast": r"\bIBlast\b",
        "Web": r"\bweb application\b", "API": r"\bREST(?:ful)? API\b",
    }
    for name, pattern in signatures.items():
        if re.search(pattern, evidence, re.I):
            tech.add(name)
    if "TypeScript" in languages and ".tsx" in files and re.search(r"\bReact\b", evidence):
        tech.add("React")
    if "Solidity" in languages or "Vyper" in languages:
        if re.search(r"\bERC[ -]?20\b", about, re.I):
            tech.add("ERC-20")
        tech.add("EVM")
    if "Solana" in tech:
        if re.search(r"\bAnchor(?:'s| framework| close| program)|anchor_lang::", evidence):
            tech.add("Anchor")
        if re.search(r"\bSPL[ -]tokens?\b", evidence, re.I):
            tech.add("SPL")
    if "Move" in languages:
        if re.search(r"\b(?:built on Movement|Movement Labs|Movement Network)\b", about, re.I):
            tech.add("Movement")
        elif re.search(r"\bAptos Move\b|aptos_framework::", evidence):
            tech.add("Aptos")
        elif re.search(r"\bSui Move\b|\buse sui::", evidence):
            tech.add("Sui")
    if "Web" in tech and "TypeScript" not in languages and re.search(r"\b(?:load[s]? external JavaScript|JavaScript resources)\b", evidence):
        if "JavaScript" not in languages:
            languages.append("JavaScript")
    if "React Native" in tech:
        tech.discard("React")
    return languages[:8], [name for name in (*TECHNOLOGIES, "Anchor") if name in tech][:10]


def brand(value):
    return re.sub("[^a-z0-9]", "", value.lower())


def sources(text, path, links):
    # Compare only the public project name and the named party on page one.
    parts = sections(text)
    front = clean(text.split("\f", 1)[0])[:1600]
    prepared = re.search(r"(?i)prepared for\s*:\s*([^\n]{2,90})", front)
    title = re.sub(r"(?i)^.*?report\s*-\s*", "", Path(path).stem).split(" - ")[0]
    names = {brand(title)}
    if prepared:
        names.add(brand(re.sub(r"(?i)\s+(?:ltd|inc|llc|association|foundation|s\.r\.[oc])\.?\s*$", "", prepared[1])))
    names = {n for n in names if 3 <= len(n) <= 64 and n not in {"monethic","github","audit","report","client","anonymous"}}
    def matches(value):
        key = brand(value)
        return key in names or any(key == n + suffix or n == key + suffix for n in names
                                    for suffix in ("labs", "network", "finance", "protocol", "sol", "chain") if len(key) >= 4)
    orgs, domains = [], []
    corpus = "\n".join([front, parts["scope"], parts["project"], links])
    bare = re.findall(r"(?im)^(?:website|domain|homepage|project url|url)\s*:\s*([a-z0-9.-]+\.[a-z]{2,24})(?=[/\s]|$)", corpus)
    corpus += "".join("\nhttps://"+host for host in bare)
    for raw in re.findall(r"https?://[^\s<>\x22]+", corpus, re.I):
        try:
            url = urlsplit(raw.rstrip(".,;)]"))
            host = (url.hostname or "").lower()
            if url.username or url.password or url.port or not re.fullmatch(r"[a-z0-9.-]{3,180}", host):
                continue
        except ValueError:
            continue
        if host == "github.com":
            org = url.path.split("/")[1]
            if re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9-]{0,38}", org) and matches(org):
                orgs.append(org)
        else:
            labels = host.split(".")
            if len(labels) >= 2 and matches(labels[-2]) and re.fullmatch(r"[a-z]{2,24}", labels[-1]):
                domains.append(".".join(labels[-2:]))
    return list(dict.fromkeys(orgs))[:2], list(dict.fromkeys(domains))[:2]


def placeholder(logo):
    # Reject common 5x5 GitHub identicons and the stock hosting-provider favicon.
    def pixel(x, y):
        return logo.getpixel((int(logo.width*x),int(logo.height*y)))

    def gray(x, y, value):
        *rgb, alpha = pixel(x,y)
        return alpha > 235 and all(abs(v-value) < 12 for v in rgb)

    if all(gray(x,y,240) for x in (.035,.965) for y in (.035,.965)):
        centers = [(1+i)/6 for i in range(5)]
        grid = [[gray(x,y,240) for x in centers] for y in centers]
        if all(row == row[::-1] for row in grid) and any(not all(row) for row in grid):
            return True
    return (all(gray(x,y,255) for x,y in [(.5,.4),(.38,.6),(.62,.6)]) and
            all(gray(x,y,0) for x,y in [(.5,.16),(.3,.4),(.7,.4),(.5,.78),(.2,.6),(.8,.6)]))


def webp(data):
    try:
        with Image.open(io.BytesIO(data), formats=["PNG", "JPEG", "WEBP", "ICO"]) as image:
            if min(image.size) < 32 or max(image.size) > 2048 or max(image.size) > 2 * min(image.size):
                raise ValueError("Invalid logo dimensions")
            logo = image.convert("RGBA")
            if placeholder(logo) or not logo.getbbox() or all(a == b for a,b in logo.getextrema()):
                raise ValueError("Empty logo")
            logo.thumbnail((128,128), Image.Resampling.LANCZOS)
            logo.info.clear()
            output = io.BytesIO()
            logo.save(output, "WEBP", quality=90)
            return output.getvalue()
    except (OSError, UnidentifiedImageError, Image.DecompressionBombError) as error:
        raise ValueError("Invalid logo") from error


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def download(url):
    # Never contact a hostname supplied by a PDF or send it the repository token.
    opener = urllib.request.build_opener(NoRedirect)
    for _ in range(2):
        try:
            with opener.open(url, timeout=7) as reply:
                data = reply.read(1024*1024+1)
                if len(data) > 1024*1024:
                    raise ValueError("Oversized logo")
                return webp(data)
        except urllib.error.HTTPError as error:
            location = error.headers.get("Location","")
            if error.code not in {301,302,307,308} or not re.fullmatch(r"https://t[0-9]+\.gstatic\.com/faviconV2\?.+",location):
                raise
            url = location
    raise ValueError("Unexpected redirect")


@cache
def protocols():
    # One shared public directory per batch. No project names or PDF data are sent.
    try:
        with urllib.request.build_opener(NoRedirect).open("https://api.llama.fi/protocols",timeout=12) as result:
            data = json.loads(result.read(20*1024*1024))
            return data if isinstance(data,list) else []
    except (OSError,ValueError):
        return []


def directory_icon(records, path, technologies):
    project = brand(re.sub(r"(?i)^.*?report\s*-\s*", "", Path(path).stem).split(" - ")[0])
    _, images = discovery.directory(records,(project,),technologies)
    return images[0] if images else None


@cache
def picture(url):
    try:
        return download(url)
    except discovery.NETWORK_FAILURES:
        return None


@cache
def official_icon(host, identities):
    return discovery.site_icon(host,identities,webp) or picture("https://www.google.com/s2/favicons?sz=128&domain="+host)


@cache
def portfolio():
    try:
        return Path("README.md").read_text(encoding="utf-8")
    except OSError:
        return ""


def find_logo(text,path,links,identities,languages,technologies):
    orgs, domains = sources(text,path,links)
    for org in orgs:
        profile = discovery.github("orgs/"+org)
        if profile.get("type")!="Organization" or profile.get("login","").lower()!=org.lower():
            continue
        if type(profile.get("id")) is int and profile["id"]>0:
            avatar = picture(f"https://avatars.githubusercontent.com/u/{profile['id']}?s=128&v=4")
            if avatar:
                return avatar,"github"
    # Names extracted from PDF links alone never grant direct network access.
    for domain in domains:
        if data:=picture("https://www.google.com/s2/favicons?sz=128&domain="+domain):
            return data,"domain"
    if not identities:
        return None,None
    for host in discovery.portfolio_sites(portfolio(),identities,languages+technologies):
        if data:=official_icon(host,identities):
            return data,"portfolio-site"
    if discovery.NETWORKS.intersection(technologies):
        sites, images = discovery.directory(protocols(),identities,technologies)
        for host in sites:
            if data:=official_icon(host,identities):
                return data,"directory-site"
        for url in images:
            if data:=picture(url):
                return data,"directory"
        for name in identities:
            url = discovery.token_icon(name,text,technologies)
            if url and (data:=picture(url)):
                return data,"token-contract"
    # Only use the project label from the public filename in GitHub searches.
    titles = discovery.names(path,"")
    if titles and (candidate:=discovery.github_candidates(titles[0],technologies)):
        host, account = candidate
        if data:=official_icon(host,identities):
            return data,"github-site"
        if data:=picture(f"https://avatars.githubusercontent.com/u/{account}?s=128&v=4"):
            return data,"github-search"
    return None,None


def extract(item):
    pdf = subprocess.check_output(["git","cat-file","blob",item["sha"]],timeout=30)
    text = subprocess.check_output(["pdftotext","-layout","-l","180","-","-"],
                                   input=pdf,timeout=45,stderr=subprocess.DEVNULL)
    try:
        urls = subprocess.check_output(["pdfinfo","-f","1","-l","10","-url","-"],
                                       input=pdf,timeout=15,stderr=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        urls = b""
    return text[:2000000].decode("utf-8","replace"), urls[:65536].decode("utf-8","replace")


def reuse(info, previous, out):
    if not info or info.get("version") != VERSION or info.get("retry"):
        return False
    key = info.get("logo")
    if not key:
        return False
    if not re.fullmatch(r"[a-f0-9]{64}",key):
        return False
    file = previous / (key+".webp")
    if not file.is_file() or file.is_symlink() or file.stat().st_size > 128*1024:
        return False
    data = file.read_bytes()
    if hashlib.sha256(data).hexdigest() != key:
        return False
    (out / file.name).write_bytes(data)
    return True


def enrich(tree, old, previous, out):
    before = {(i["path"],i["sha"]): i.get("metadata") for i in old}
    confirmed, missing = {}, []
    errors = 0
    # Give new files priority over repeated searches for previously unresolved projects.
    for item in sorted(tree,key=lambda i:(i["path"],i["sha"]) in before):
        meta = before.get((item["path"],item["sha"]))
        identities = discovery.names(item["path"],"")
        if not reuse(meta,previous,out):
            try:
                raw, links = extract(item)
                text = clean(raw)
                languages, technologies = classify(text)
                meta = {"version":VERSION,"languages":languages,"technologies":technologies}
                identities = discovery.names(item["path"],text)
                data, kind = find_logo(text,item["path"],links,identities,languages,technologies)
                if data:
                    digest = hashlib.sha256(data).hexdigest()
                    (out / (digest+".webp")).write_bytes(data)
                    meta.update(logo=digest,logoSource=kind)
                else:
                    meta["retry"] = True
            except (*discovery.NETWORK_FAILURES,SyntaxError):
                errors += 1
                print("::warning::Metadata unavailable for Git blob "+item["sha"])
                if not meta:
                    continue
                meta["retry"] = True
        item["metadata"] = meta
        if not meta.get("logo"):
            missing.append((meta,identities))
        elif meta.get("logoSource")!="same-project":
            for identity in identities:
                confirmed.setdefault(identity,set()).add(meta["logo"])
    # Do not let one ambiguous alias or a chain of inferred matches propagate icons.
    for meta,identities in missing:
        choices = set().union(*(confirmed.get(identity,set()) for identity in identities))
        if len(choices)==1:
            meta.update(logo=choices.pop(),logoSource="same-project")
            meta.pop("retry",None)
    with open(os.environ["GITHUB_STEP_SUMMARY"],"a",encoding="utf-8") as summary:
        entries = [item.get("metadata",{}) for item in tree]
        detected = sum(bool(m.get("languages") or m.get("technologies")) for m in entries)
        icons = sum(bool(m.get("logo")) for m in entries)
        shared = sum(m.get("logoSource")=="same-project" for m in entries)
        summary.write(f"Recognized stacks: {detected}/{len(tree)} · Logos: {icons}/{len(tree)} "
                      f"({icons-shared} sourced, {shared} matched across reports) · Extraction errors: {errors}\n")


if __name__ == "__main__":
    previous, out = map(Path,sys.argv[1:])
    old_file = previous/"index.json"
    old = json.loads(old_file.read_bytes())["tree"] if old_file.exists() else []
    index = out/"index.json"
    result = json.loads(index.read_bytes())
    enrich(result["tree"],old,previous,out)
    if os.environ.get("GITHUB_OUTPUT"):
        logo_missing = any(m.get("metadata",{}).get("logo") and
                           not (previous/(m["metadata"]["logo"]+".webp")).is_file() for m in result["tree"])
        changed = result["tree"] != old or logo_missing or os.environ.get("RENDERED") == "true"
        with open(os.environ["GITHUB_OUTPUT"],"a",encoding="utf-8") as output:
            output.write("changed="+str(changed).lower()+"\n")
    index.write_text(json.dumps(result,ensure_ascii=False,separators=(",",":"))+"\n",encoding="utf-8")
