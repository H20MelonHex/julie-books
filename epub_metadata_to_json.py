#!/usr/bin/env python3
"""
epub_metadata_to_json.py (v2 — with cover extraction)

Scan a folder (recursively) for .epub files, extract their metadata AND
their actual cover image, and write:
  - a JSON file with all metadata (including a "cover_url" pointing at
    the extracted image)
  - a covers/ subfolder full of the extracted cover images

Usage:
    python3 epub_metadata_to_json.py /path/to/epub/folder -o library.json --pretty
    python3 epub_metadata_to_json.py /path/to/epub/folder --no-recursive
    python3 epub_metadata_to_json.py /path/to/epub/folder --no-covers   # skip cover extraction

No third-party dependencies required (stdlib only: zipfile, xml.etree).
"""

import argparse
import json
import posixpath
import re
import sys
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

NS = {
    "container": "urn:oasis:names:tc:opendocument:xmlns:container",
    "opf": "http://www.idpf.org/2007/opf",
    "dc": "http://purl.org/dc/elements/1.1/",
}


def find_opf_path(zf: zipfile.ZipFile) -> str:
    with zf.open("META-INF/container.xml") as f:
        tree = ET.parse(f)
    root = tree.getroot()
    rootfile = root.find(".//container:rootfile", NS)
    if rootfile is None or "full-path" not in rootfile.attrib:
        raise ValueError("Could not locate rootfile in container.xml")
    return rootfile.attrib["full-path"]


def text_or_none(elem):
    if elem is not None and elem.text:
        return elem.text.strip()
    return None


def find_cover_href(metadata, manifest):
    """Try EPUB3 properties="cover-image", then EPUB2 <meta name="cover">,
    then a manifest item whose id/href hints it's a cover image."""
    if manifest is not None:
        for item in manifest:
            props = item.attrib.get("properties", "")
            if "cover-image" in props:
                return item.attrib.get("href")

    if metadata is not None:
        metas = metadata.findall("opf:meta", NS) or metadata.findall(".//{*}meta")
        for m in metas:
            if m.attrib.get("name") == "cover":
                cover_id = m.attrib.get("content")
                if cover_id and manifest is not None:
                    for item in manifest:
                        if item.attrib.get("id") == cover_id:
                            return item.attrib.get("href")

    if manifest is not None:
        for item in manifest:
            item_id = item.attrib.get("id", "").lower()
            media_type = item.attrib.get("media-type", "")
            href = item.attrib.get("href", "").lower()
            if media_type.startswith("image/") and ("cover" in item_id or "cover" in href):
                return item.attrib.get("href")

    return None


def safe_slug(name: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9._-]+", "_", name).strip("_")
    return slug or "cover"


def extract_metadata(epub_path: Path, covers_dir, covers_url_prefix: str) -> dict:
    result = {
        "filename": epub_path.name,
        "path": str(epub_path),
        "size_bytes": None,
        "title": None,
        "authors": [],
        "publisher": None,
        "language": None,
        "date": None,
        "description": None,
        "identifiers": {},
        "subjects": [],
        "series": None,
        "series_index": None,
        "rights": None,
        "cover_found": False,
        "cover_url": None,
        "error": None,
    }

    try:
        result["size_bytes"] = epub_path.stat().st_size

        with zipfile.ZipFile(epub_path, "r") as zf:
            opf_path = find_opf_path(zf)
            opf_dir = posixpath.dirname(opf_path)

            with zf.open(opf_path) as f:
                tree = ET.parse(f)
            root = tree.getroot()

            metadata = root.find("opf:metadata", NS)
            if metadata is None:
                metadata = root.find(".//{*}metadata")

            manifest = root.find("opf:manifest", NS)
            if manifest is None:
                manifest = root.find(".//{*}manifest")

            if metadata is not None:
                result["title"] = text_or_none(metadata.find("dc:title", NS)) \
                    or text_or_none(metadata.find(".//{*}title"))

                creators = metadata.findall("dc:creator", NS) \
                    or metadata.findall(".//{*}creator")
                for c in creators:
                    if c.text and c.text.strip():
                        result["authors"].append(c.text.strip())

                result["publisher"] = text_or_none(metadata.find("dc:publisher", NS)) \
                    or text_or_none(metadata.find(".//{*}publisher"))

                result["language"] = text_or_none(metadata.find("dc:language", NS)) \
                    or text_or_none(metadata.find(".//{*}language"))

                result["date"] = text_or_none(metadata.find("dc:date", NS)) \
                    or text_or_none(metadata.find(".//{*}date"))

                result["description"] = text_or_none(metadata.find("dc:description", NS)) \
                    or text_or_none(metadata.find(".//{*}description"))

                result["rights"] = text_or_none(metadata.find("dc:rights", NS)) \
                    or text_or_none(metadata.find(".//{*}rights"))

                subjects = metadata.findall("dc:subject", NS) \
                    or metadata.findall(".//{*}subject")
                for s in subjects:
                    if s.text and s.text.strip():
                        result["subjects"].append(s.text.strip())

                identifiers = metadata.findall("dc:identifier", NS) \
                    or metadata.findall(".//{*}identifier")
                for idf in identifiers:
                    if not (idf.text and idf.text.strip()):
                        continue
                    scheme = None
                    for key, val in idf.attrib.items():
                        if key.endswith("scheme"):
                            scheme = val.lower()
                            break
                    label = scheme or idf.attrib.get(
                        "id", f"id{len(result['identifiers'])}"
                    )
                    result["identifiers"][label] = idf.text.strip()

                metas = metadata.findall("opf:meta", NS) \
                    or metadata.findall(".//{*}meta")
                for m in metas:
                    name = m.attrib.get("name")
                    content = m.attrib.get("content")
                    if name == "calibre:series" and content:
                        result["series"] = content.strip()
                    elif name == "calibre:series_index" and content:
                        result["series_index"] = content.strip()

            cover_href = find_cover_href(metadata, manifest)
            if cover_href:
                cover_full_path = posixpath.normpath(posixpath.join(opf_dir, cover_href))
                try:
                    cover_bytes = zf.read(cover_full_path)
                    result["cover_found"] = True
                    if covers_dir is not None:
                        ext = Path(cover_href).suffix or ".jpg"
                        out_name = safe_slug(epub_path.stem) + ext
                        out_path = covers_dir / out_name
                        out_path.write_bytes(cover_bytes)
                        result["cover_url"] = f"{covers_url_prefix}{out_name}"
                except KeyError:
                    pass  # referenced cover file wasn't actually in the zip

    except Exception as e:
        result["error"] = f"{type(e).__name__}: {e}"

    return result


def main():
    parser = argparse.ArgumentParser(
        description="Extract metadata (and cover images) from a folder of EPUB files into JSON."
    )
    parser.add_argument("folder", type=str, help="Folder containing .epub files")
    parser.add_argument(
        "-o", "--output", type=str, default="epub_metadata.json",
        help="Output JSON file path (default: epub_metadata.json)"
    )
    parser.add_argument(
        "--no-recursive", action="store_true",
        help="Only scan the top-level folder, don't recurse into subfolders"
    )
    parser.add_argument(
        "--pretty", action="store_true",
        help="Pretty-print the JSON output (indent=2)"
    )
    parser.add_argument(
        "--covers-dir", type=str, default="covers",
        help='Subfolder (relative to the output JSON) to save cover images into (default: "covers")'
    )
    parser.add_argument(
        "--no-covers", action="store_true",
        help="Skip cover image extraction entirely (metadata only, faster)"
    )
    args = parser.parse_args()

    folder = Path(args.folder).expanduser().resolve()
    if not folder.is_dir():
        print(f"Error: {folder} is not a directory", file=sys.stderr)
        sys.exit(1)

    pattern = "**/*.epub" if not args.no_recursive else "*.epub"
    epub_files = sorted(folder.glob(pattern))

    if not epub_files:
        print(f"No .epub files found in {folder}", file=sys.stderr)
        sys.exit(0)

    out_path = Path(args.output).expanduser().resolve()
    covers_dir = None
    covers_url_prefix = ""
    if not args.no_covers:
        covers_dir = out_path.parent / args.covers_dir
        covers_dir.mkdir(parents=True, exist_ok=True)
        covers_url_prefix = f"{args.covers_dir.rstrip('/')}/"

    print(f"Found {len(epub_files)} epub file(s). Extracting metadata"
          f"{' and covers' if covers_dir else ''}...")

    results = []
    errors = 0
    covers_extracted = 0
    for i, path in enumerate(epub_files, 1):
        print(f"  [{i}/{len(epub_files)}] {path.name}")
        meta = extract_metadata(path, covers_dir, covers_url_prefix)
        if meta["error"]:
            errors += 1
        if meta.get("cover_url"):
            covers_extracted += 1
        results.append(meta)

    with open(out_path, "w", encoding="utf-8") as f:
        if args.pretty:
            json.dump(results, f, indent=2, ensure_ascii=False)
        else:
            json.dump(results, f, ensure_ascii=False)

    print(f"\nDone. Wrote {len(results)} records to {out_path}")
    if covers_dir:
        print(f"Extracted {covers_extracted} cover image(s) to {covers_dir}")
    if errors:
        print(f"Warning: {errors} file(s) had errors during extraction.")


if __name__ == "__main__":
    main()
