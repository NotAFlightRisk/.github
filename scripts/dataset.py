# /// script
# requires-python = ">=3.12"
# dependencies = ["huggingface-hub==2.5.0", "markdown==3.11.4", "pyyaml==6.0.4"]
# ///
"""Send a repo's dataset/ folder to Hugging Face or Zenodo, from the repo's root."""

import argparse
import hashlib
import json
import os
import re
import subprocess
from datetime import date
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import markdown
import yaml
from huggingface_hub import HfApi

ZENODO = "https://zenodo.org/api"
DATA = Path("dataset")


def zenodo(method, url, body=None):
    raw = isinstance(body, bytes)
    data = body if raw or body is None else json.dumps(body).encode()
    headers = {
        "Authorization": f"Bearer {os.environ['ZENODO_TOKEN']}",
        "Content-Type": "application/octet-stream" if raw else "application/json",
    }
    url = url if url.startswith("http") else ZENODO + url
    try:
        with urlopen(Request(url, data, headers, method=method)) as response:
            text = response.read()
    except HTTPError as error:
        if error.code == 404 and method == "GET":
            return None
        raise SystemExit(f"Zenodo said no to {method} {url}: {error.read().decode()}")
    return json.loads(text) if text else None


def files():
    return sorted(path for path in DATA.iterdir() if path.is_file())


def md5(path):
    return "md5:" + hashlib.md5(path.read_bytes()).hexdigest()


def creator(author):
    name = author.get("name") or f"{author['family-names']}, {author['given-names']}"
    orcid = author.get("orcid", "").rsplit("/", 1)[-1]
    person = {"name": name, "affiliation": author.get("affiliation"), "orcid": orcid}
    return {key: value for key, value in person.items() if value}


def metadata(tag, hf_repo):
    cff = yaml.safe_load(Path("CITATION.cff").read_text())
    card = (DATA / "README.md").read_text()
    body = re.sub(r"\A---\n.*?\n---\n", "", card, flags=re.S)
    related = [
        (cff.get("repository-code"), "isSupplementTo"),
        (cff.get("url"), "isDocumentedBy"),
        (hf_repo and f"https://huggingface.co/datasets/{hf_repo}", "isVariantFormOf"),
    ]
    return {
        "upload_type": "dataset",
        "title": cff["title"],
        "creators": [creator(author) for author in cff["authors"]],
        "description": markdown.markdown(body, extensions=["tables"]),
        "keywords": cff.get("keywords", []),
        "license": cff["license"].lower(),
        "access_right": "open",
        "version": tag,
        "publication_date": date.today().isoformat(),
        "related_identifiers": [
            {"identifier": link, "relation": relation}
            for link, relation in related
            if link
        ],
    }


def fill(deposit, tag, hf_repo):
    for old in zenodo("GET", deposit["links"]["files"]):
        zenodo("DELETE", old["links"]["self"])
    for path in files():
        zenodo("PUT", f"{deposit['links']['bucket']}/{path.name}", path.read_bytes())
    zenodo("PUT", deposit["links"]["self"], {"metadata": metadata(tag, hf_repo)})


def draft(args):
    deposit = zenodo("POST", "/deposit/depositions", {})
    fill(deposit, args.tag, args.hf_repo)
    print(f"Concept DOI: 10.5281/zenodo.{deposit['conceptrecid']}")
    print(f"Record id: {deposit['id']}")
    print(f"Draft: {deposit['links']['html']}")


def publish(args):
    latest = zenodo("GET", f"/records/{args.zenodo_id}/versions/latest")
    if latest is None:
        deposit = zenodo("GET", f"/deposit/depositions/{args.zenodo_id}")
        if deposit is None:
            raise SystemExit(f"Zenodo has no record or draft {args.zenodo_id}")
    else:
        theirs = {file["key"]: file["checksum"] for file in latest["files"]}
        if theirs == {path.name: md5(path) for path in files()}:
            return print(f"Zenodo already has these, as {latest['metadata']['version']}")
        newer = zenodo("POST", f"/deposit/depositions/{latest['id']}/actions/newversion")
        deposit = zenodo("GET", newer["links"]["latest_draft"])
    fill(deposit, args.tag, args.hf_repo)
    print(zenodo("POST", deposit["links"]["publish"])["doi_url"])


def huggingface(args):
    api = HfApi()
    api.create_repo(args.hf_repo, repo_type="dataset", exist_ok=True)
    api.upload_folder(
        repo_id=args.hf_repo,
        repo_type="dataset",
        folder_path=DATA,
        delete_patterns="*",
        commit_message=f"Data from {args.tag}",
    )


def latest_release():
    command = ["gh", "release", "view", "--json", "tagName", "--jq", ".tagName"]
    return subprocess.check_output(command, text=True).strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["draft", "zenodo", "huggingface"])
    parser.add_argument("--hf-repo", help="like NotAFlightRisk/enshittification-index")
    parser.add_argument("--zenodo-id", help="the record id that draft printed")
    parser.add_argument("--tag", help="defaults to the latest release")
    args = parser.parse_args()
    if args.mode == "zenodo" and not args.zenodo_id:
        parser.error("zenodo needs --zenodo-id")
    if args.mode == "huggingface" and not args.hf_repo:
        parser.error("huggingface needs --hf-repo")
    args.tag = args.tag or latest_release()
    {"draft": draft, "zenodo": publish, "huggingface": huggingface}[args.mode](args)


if __name__ == "__main__":
    main()
