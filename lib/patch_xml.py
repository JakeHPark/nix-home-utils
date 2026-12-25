import json
import os
from pathlib import Path
import stat
import sys
import tempfile

from lxml import etree


def patch_child(parent, spec, parent_location):
    name = spec["name"]
    location = f"{parent_location}/{name}"
    match = spec.get("match", {})
    attributes = spec.get("setAttributes", {})
    for key, value in match.items():
        if key in attributes and attributes[key] != value:
            raise ValueError(f"{location}: setAttributes changes matching attribute {key!r}")

    matches = [
        child
        for child in parent
        if child.tag == name and all(child.get(key) == value for key, value in match.items())
    ]
    if len(matches) > 1:
        raise ValueError(f"{location}: matched {len(matches)} children, expected at most one")
    if matches:
        return patch_element(matches[0], spec, location)
    if not spec.get("ensureExists", True):
        return False

    # An unqualified child needs to reset an inherited default namespace.
    use_empty_namespace = etree.QName(name).namespace is None and parent.nsmap.get(None)
    child = etree.SubElement(parent, name, attrib=match, nsmap={None: ""} if use_empty_namespace else None)
    patch_element(child, spec, location)
    return True


def patch_element(element, spec, location):
    text = spec.get("text")
    children = spec.get("children", [])
    if text is not None and (children or len(element)):
        raise ValueError(f"{location}: text can only be set on an element with no child nodes")

    attributes = spec.get("setAttributes", {})
    for name in attributes.keys() | spec.get("match", {}).keys():
        if name == "xmlns" or etree.QName(name).namespace == "http://www.w3.org/2000/xmlns/":
            raise ValueError(f"{location}: namespace declarations cannot be patched as attributes")

    changed = False
    for name, value in attributes.items():
        if element.get(name) != value:
            element.set(name, value)
            changed = True

    if text is not None and (element.text or "") != text:
        element.text = text
        changed = True

    for child in children:
        if patch_child(element, child, location):
            changed = True

    return changed


def atomic_write(path, tree, mode):
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, filename = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.tmp.")
    temporary = Path(filename)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            tree.write(
                handle,
                encoding=tree.docinfo.encoding or "UTF-8",
                xml_declaration=True,
                standalone=tree.docinfo.standalone,
            )
            if mode is not None:
                handle.flush()
                os.fchmod(handle.fileno(), mode)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def patch_xml(path, spec):
    name = spec["name"]
    parser = etree.XMLParser(
        load_dtd=False,
        resolve_entities=False,
        no_network=True,
        strip_cdata=False,
    )
    try:
        source = path.open("rb")
    except FileNotFoundError:
        tree = etree.ElementTree(etree.Element(name))
        mode = None
    else:
        with source:
            tree = etree.parse(source, parser)
            mode = stat.S_IMODE(os.fstat(source.fileno()).st_mode)

    root = tree.getroot()
    if root.tag != name:
        raise ValueError(f"expected root element {name!r}, found {root.tag!r}")
    changed = patch_element(root, spec, f"/{name}")
    if changed or mode is None:
        atomic_write(path, tree, mode)


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: patch-xml PATH PATCH_JSON_FILE")

    path = Path(sys.argv[1])
    try:
        with open(sys.argv[2], encoding="utf-8") as spec_file:
            spec = json.load(spec_file)
        patch_xml(path, spec)
    except (OSError, ValueError, etree.LxmlError) as error:
        raise SystemExit(f"patch-xml: {path}: {error}") from None


if __name__ == "__main__":
    main()
