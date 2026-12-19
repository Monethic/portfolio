"""Regression checks for report metadata. All inputs are synthetic."""
from io import BytesIO
from unittest import TestCase, main
from unittest.mock import patch
from tempfile import TemporaryDirectory
from pathlib import Path
import os
import report_metadata as reports

from PIL import Image, ImageDraw

from report_metadata import classify, sources, webp, directory_icon


class MetadataTest(TestCase):
    def test_share_only_one_consistent_mark_and_ignore_old_empty_cache(self):
        blob = "1"*40
        token = {"type":"blob","path":"audit-reports/Smart Contract Audit Report - Blue Whale Token - Final.pdf","sha":blob}
        chain = {"type":"blob","path":"audit-reports/Blockchain Audit Report - Blue Whale - Final.pdf","sha":"2"*40}
        old = [{**token,"metadata":{"version":1,"languages":[],"technologies":[]}}]
        def find(text,path,*_):
            return (b"example","github") if path==chain["path"] else (None,None)
        with TemporaryDirectory() as path,patch.dict(os.environ,{"GITHUB_STEP_SUMMARY":path+"/summary"}), \
             patch.object(reports,"extract",return_value=("Prepared for:\nBlue Whale Association\nDate:\n2026\fScope\nSubstrate","")), \
             patch.object(reports,"find_logo",side_effect=find):
            reports.enrich([token,chain],old,Path(path),Path(path))
            self.assertEqual(token["metadata"]["logo"],chain["metadata"]["logo"])
            self.assertEqual(token["metadata"]["logoSource"],"same-project")
            self.assertNotIn("retry",token["metadata"])
            self.assertEqual(token["metadata"]["technologies"],["Substrate"])

    def test_require_unique_name_and_matching_chain_for_directory_logos(self):
        project = {"name":"My Launchpad","chains":["Solana"],"logo":"https://icons.llamao.fi/icons/protocols/my-launchpad"}
        path = "audit-reports/Smart Contract Audit Report - My Launchpad - Final.pdf"
        self.assertEqual(directory_icon([project],path,["Solana"]),project["logo"])
        self.assertIsNone(directory_icon([project,project],path,["Solana"]))
        self.assertIsNone(directory_icon([project],path,["Sui"]))
        self.assertIsNone(directory_icon([project],path.replace("My Launchpad","My Launchpad V2"),["Solana"]))
        self.assertIsNone(directory_icon([dict(project,logo="https://attacker.invalid/")],path,["Solana"]))

    def test_scope_and_files_over_bio_and_comparisons(self):
        text = """About Auditor
Experienced in Solidity, Substrate, Rust, JS, Move, and CosmWasm. Read old.sol
Scope
NEAR contracts written in Rust, in src/pay.rs
Out of scope
Solana programs in old.py and Ethereum contracts
Technical summary
Example of a JavaScript client, unlike Solidity.
near_sdk::serde
"""
        self.assertEqual(classify(text), (["Rust"], ["NEAR"]))

    def test_programming_languages_need_evidence(self):
        self.assertEqual(classify("Scope\nWe move near the gate and go live on Friday."), ([], []))
        self.assertEqual(classify("Scope\nSolana programs"), ([], ["Solana"]))
        self.assertEqual(classify("Scope\nvault.move\nTechnical summary\nAptos Move"),
                         (["Move"], ["Aptos"]))
        languages, tech = classify("Scope\nCosmWasm contracts\nsrc/a.rs\nlib.rs")
        self.assertEqual(languages, ["Rust"])
        self.assertIn("CosmWasm", tech)
        self.assertNotIn("Cosmos SDK", tech)

    def test_app_and_infra(self):
        self.assertEqual(classify("Tech stack: React, TypeScript, AWS\nOut of scope: Java, Solidity"),
                         (["TypeScript"],["React","AWS"]))
        self.assertEqual(classify("About auditor\nPython, C++\nScope of work\nLanguage: Go\nPlatform: Kubernetes"),
                         (["Go"],["Kubernetes"]))
        languages, tech = classify("Scope\nReact dashboard with API in TypeScript. src/main.tsx\nAWS, Kubernetes and Terraform")
        self.assertEqual(languages, ["TypeScript"])
        self.assertEqual(set(tech), {"React", "API", "AWS", "Kubernetes", "Terraform"})
        self.assertEqual(classify("Scope\ncontracts/token.sol\nERC-20"), (["Solidity"], ["EVM", "ERC-20"]))
        self.assertEqual(classify("Scope\nBackend in Go and Python. https://docs.rs/reference/")[0],
                         ["Go", "Python"])

    def test_ignore_unrelated_links_and_personal_names(self):
        path = "audit-reports/Smart Contract Audit Report - New Brand - Final.pdf"
        header = "New Brand\nPrepared for:\nNew Brand Ltd.\nDate:\n01.02.2026\f"
        links = """Scope
https://github.com/NewBrand-labs/app
https://github.com/random-dev/brand
https://github.com/newbrand-attacker/repo
https://github.com/Monethic/portfolio
https://docs.newbrand.io/docs
https://newbrand.io.blah.invalid/
https://newbrand.io@fake.test/
https://owasp.org/
https://localhost/
https://127.0.0.1/
"""
        self.assertEqual(sources(header+links, path, ""), (["NewBrand-labs"], ["newbrand.io"]))
        self.assertEqual(sources(header, path, "https://github.com/newbrand/app"), (["newbrand"], []))
        self.assertEqual(sources(header, path, "https://othersite.org/"), ([], []))
        self.assertEqual(sources(header+"Scope\nWebsite: app.newbrand.io/dashboard",path,""), ([],["newbrand.io"]))

    def test_generated_avatars_and_host_icons_are_not_project_logos(self):
        avatar = Image.new("RGB", (120,120), (240,240,240))
        draw = ImageDraw.Draw(avatar)
        for x,y in [(10,10),(90,10),(50,50),(10,90),(90,90)]:
            draw.rectangle((x,y,x+19,y+19), fill="purple")
        hosting = Image.new("RGBA", (128,128))
        draw = ImageDraw.Draw(hosting)
        draw.ellipse((0,0,127,127), fill="black")
        draw.polygon([(64,32),(32,87),(96,87)], fill="white")
        for icon in [avatar,hosting]:
            data = BytesIO()
            icon.save(data,format="PNG")
            with self.assertRaises(ValueError):
                webp(data.getvalue())

    def test_logo_is_bounded_decoded_and_reencoded(self):
        image = Image.new("RGB", (192,192), "green")
        ImageDraw.Draw(image).ellipse((20,30,125,140), fill="white")
        data = BytesIO()
        image.save(data, format="PNG")
        result = webp(data.getvalue())
        self.assertEqual(result[8:12], b"WEBP")
        self.assertEqual(Image.open(BytesIO(result)).size,(128,128))
        for bad in [b"not an image", b"<svg></svg>"]:
            with self.assertRaises(ValueError):
                webp(bad)


if __name__ == "__main__":
    main()
