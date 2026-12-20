#!/usr/bin/python3
"""Merge the translation tables into the bundled gettext catalogs. Requires GNU gettext."""
import gettext
import io
import json
import re
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
CATALOGS = HERE.parent / "usr/share/linuxmint/locale"
SINGULAR = "%d package in progress or queued"
PLURAL = "%d packages in progress or queued"


def quote(text):
    return json.dumps(text, ensure_ascii=False)


def compile_catalog(path, queued, active, counts, waiting, updating, catalog_search):
    with path.open("rb") as stream:
        existing = gettext.GNUTranslations(stream)
    n = int(re.search(r"nplurals=(\d+)", existing.info()["plural-forms"])[1])
    forms = counts.split("|")
    if len(forms) == 1:
        forms *= n
    if len(forms) != n or not all(value.count("%d") == 1 for value in forms):
        raise ValueError(f"Invalid plural translations in {path}")
    messages = {"Queued": queued, "In progress": active, "Waiting": waiting, "Updating": updating,
                "Search the catalog": catalog_search}
    source = subprocess.check_output(["msgunfmt", "--no-wrap", path], encoding="utf-8")
    keys = {f"msgid {quote(key)}" for key in [*messages, SINGULAR]}
    blocks = [block for block in source.strip().split("\n\n")
              if block and keys.isdisjoint(block.splitlines())]
    if not blocks:
        # msgunfmt omits the header for an otherwise empty catalog.
        blocks.append('msgid ""\nmsgstr ' + quote(existing.gettext("")))
    for key, value in messages.items():
        blocks.append(f"msgid {quote(key)}\nmsgstr {quote(value)}")
    plural = [f"msgid {quote(SINGULAR)}", f"msgid_plural {quote(PLURAL)}"]
    plural.extend(f"msgstr[{i}] {quote(value)}" for i, value in enumerate(forms))
    blocks.append("\n".join(plural))
    result = subprocess.check_output(["msgfmt", "--check-format", "-o", "-", "-"],
                                     input=("\n\n".join(blocks) + "\n").encode())
    updated = gettext.GNUTranslations(io.BytesIO(result))
    for key, original in existing._catalog.items():
        if key not in messages and not (isinstance(key, tuple) and key[0] == SINGULAR):
            if updated._catalog.get(key) != original:
                raise ValueError(f"Unrelated translation changed in {path}: {key}")
    for key, value in messages.items():
        if updated.gettext(key) != value:
            raise ValueError(f"Missing {key} in {path}")
    for count in range(201):
        translated = updated.ngettext(SINGULAR, PLURAL, count)
        if translated % count != forms[updated.plural(count)] % count:
            raise ValueError(f"Invalid count {count} in {path}")
    return result


def main():
    catalogs = {p.parents[1].name: p for p in CATALOGS.glob("*/LC_MESSAGES/mintinstallpp.mo")}
    catalog_search = dict(line.split("\t", 1)
                          for line in (HERE / "search.tsv").read_text(encoding="utf-8").splitlines()
                          if line and not line.startswith("#"))
    progress = {}
    for line in (HERE / "progress.tsv").read_text(encoding="utf-8").splitlines():
        if line and not line.startswith("#"):
            language, waiting, updating = line.split("\t")
            progress[language] = waiting, updating
    results = {}
    for line in (HERE / "queue.tsv").read_text(encoding="utf-8").splitlines():
        if not line or line.startswith("#"):
            continue
        language, queued, active, counts = line.split("\t")
        path = catalogs.pop(language)
        results[path] = compile_catalog(path, queued, active, counts, *progress.pop(language),
                                        catalog_search.pop(language))
    if catalogs:
        raise ValueError(f"Missing locales: {list(catalogs)}")
    if progress:
        raise ValueError(f"Unknown progress locales: {list(progress)}")
    if catalog_search:
        raise ValueError(f"Unknown search locales: {list(catalog_search)}")
    for path, data in results.items():
        if data != path.read_bytes():
            path.write_bytes(data)
    print(f"Verified {len(results)} catalogs")


if __name__ == "__main__":
    main()
