"""Resolve public Launchpad PPAs without invoking add-apt-repository."""
import gettext
import hashlib
import re
import shlex
import subprocess

import requests

_ = gettext.gettext


def latest_suite(uri):
    index = requests.get(f"{uri}/dists/", timeout=12)
    if index.status_code == 404:
        raise ValueError(_("PPA not found."))
    index.raise_for_status()
    available = set(re.findall(r'href="([a-z][a-z0-9-]*)/"', index.text))
    response = requests.get("https://api.launchpad.net/1.0/ubuntu/series", timeout=12)
    response.raise_for_status()
    releases = [series for series in response.json()["entries"]
                if series["name"] in available and
                series["status"] in ("Current Stable Release", "Supported", "Obsolete")]
    arch = subprocess.check_output(["dpkg", "--print-architecture"], text=True).strip()
    # Launchpad keeps directories even after all packages have been deleted.
    packages = re.compile(r"^ +[a-fA-F0-9]+ +[1-9][0-9]* +main/binary-" +
                          re.escape(arch) + r"/Packages$", re.MULTILINE)
    for series in sorted(releases, key=lambda s: tuple(map(int, s["version"].split("."))), reverse=True):
        suite = series["name"]
        release = requests.get(f"{uri}/dists/{suite}/Release", timeout=12)
        if release.status_code == 404:
            continue
        release.raise_for_status()
        if packages.search(release.text):
            return suite
    raise ValueError(_("No released Ubuntu version has packages for %s in this PPA.") % arch)


def parse_ppa(text):
    error = _("Enter a PPA in the form ppa:owner/archive.")
    try:
        args = shlex.split(text)
    except ValueError:
        raise ValueError(error) from None
    if args[:1] == ["sudo"]:
        args.pop(0)
    if args and args[0] in ("add-apt-repository", "apt-add-repository", "add-sources"):
        args = [arg for arg in args[1:] if arg not in ("-y", "--yes", "-n", "--no-update", "-P", "--ppa")]
    if len(args) != 1:
        raise ValueError(error)
    match = re.fullmatch(r"(?:ppa:)?~?([a-z0-9][a-z0-9+.-]*)(?:/([a-z0-9][a-z0-9+.-]*))?", args[0].lower())
    if not match:
        raise ValueError(error)
    return match[1], match[2] or "ppa"


def resolve_ppa(text):
    owner, archive = parse_ppa(text)

    uri = f"https://ppa.launchpadcontent.net/{owner}/{archive}/ubuntu"
    api = f"https://api.launchpad.net/devel/~{owner}/+archive/ubuntu/{archive}"
    suite = latest_suite(uri)
    response = requests.get(api, params={"ws.op": "getSigningKeyData"}, timeout=12)
    response.raise_for_status()
    key = response.json()
    if not isinstance(key, str) or not key.strip().startswith("-----BEGIN PGP PUBLIC KEY BLOCK-----") \
            or not key.strip().endswith("-----END PGP PUBLIC KEY BLOCK-----"):
        raise ValueError(_("Launchpad did not return a public signing key."))

    key_id = hashlib.sha256(key.encode()).hexdigest()[:24]
    path = f"/etc/apt/keyrings/mintinstall-ppa-{key_id}.asc"
    return uri, suite, path, key
