"""XMP sidecar writer for UniFile.

Writes category, tags, and rating to a .xmp file alongside the original.
If a sidecar already exists, only UniFile-managed fields are updated so that
Lightroom / Adobe / other app metadata is preserved.

Wraps the XMP document with standard <?xpacket ...?> processing instructions
that Adobe and other tools expect, but strips them before parsing so stdlib
ElementTree can read the file without the xml.parsers.expat error.
"""
from __future__ import annotations

import os
import re
import tempfile
import xml.etree.ElementTree as ET
from collections.abc import Callable, Iterable
from datetime import datetime, timezone
from functools import wraps
from typing import ParamSpec

from unifile.cloud_storage import is_placeholder_file

# ── Namespace registry ────────────────────────────────────────────────────────
_NS = {
    'x':       'adobe:ns:meta/',
    'rdf':     'http://www.w3.org/1999/02/22-rdf-syntax-ns#',
    'dc':      'http://purl.org/dc/elements/1.1/',
    'xmp':     'http://ns.adobe.com/xap/1.0/',
    'uf':      'http://ns.unifile.io/1.0/',
}
for _prefix, _uri in _NS.items():
    ET.register_namespace(_prefix, _uri)

_RDF     = f'{{{_NS["rdf"]}}}'
_DC      = f'{{{_NS["dc"]}}}'
_XMP     = f'{{{_NS["xmp"]}}}'
_UF      = f'{{{_NS["uf"]}}}'
_X       = f'{{{_NS["x"]}}}'

_XPACKET_START_RE = re.compile(rb'<\?xpacket\s+begin[^?]*\?>', re.DOTALL)
_XPACKET_END_RE   = re.compile(rb'<\?xpacket\s+end[^?]*\?>', re.DOTALL)
_Args = ParamSpec('_Args')


class UnreadableSidecar(ValueError):
    """There's a sidecar, but it can't be read. Writing a new one would lose what another app put in it."""


def _false_if_unreadable(write: Callable[_Args, bool]) -> Callable[_Args, bool]:
    @wraps(write)
    def wrapper(*args: _Args.args, **kwargs: _Args.kwargs) -> bool:
        try:
            return write(*args, **kwargs)
        except UnreadableSidecar:
            return False
    return wrapper


def _sidecar_path(file_path: str) -> str:
    return file_path + '.xmp'


def sidecar_path(file_path: str) -> str:
    """Return the UniFile XMP sidecar path for *file_path*."""
    return _sidecar_path(file_path)


def _iso_now() -> str:
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def _strip_xpacket(raw: bytes) -> bytes:
    raw = _XPACKET_START_RE.sub(b'', raw)
    raw = _XPACKET_END_RE.sub(b'', raw)
    return raw.strip()


def _indent(elem: ET.Element, level: int = 0) -> None:
    """Pretty-print indentation (in-place)."""
    pad = '\n' + '  ' * level
    if len(elem):
        if not elem.text or not elem.text.strip():
            elem.text = pad + '  '
        if not elem.tail or not elem.tail.strip():
            elem.tail = pad
        for child in elem:
            _indent(child, level + 1)
        if not child.tail or not child.tail.strip():
            child.tail = pad
    else:
        if level and (not elem.tail or not elem.tail.strip()):
            elem.tail = pad


def _build_fresh_root() -> ET.Element:
    """Build a minimal XMP document root."""
    root = ET.Element(f'{_X}xmpmeta')
    rdf  = ET.SubElement(root, f'{_RDF}RDF')
    desc = ET.SubElement(rdf, f'{_RDF}Description')
    desc.set(f'{_RDF}about', '')
    return root


def _find_desc(root: ET.Element) -> ET.Element | None:
    """Find the first rdf:Description element anywhere in the tree."""
    tag = f'{_RDF}Description'
    if root.tag == tag:
        return root
    for child in root.iter(tag):
        return child
    return None


def _gather(root: ET.Element, desc: ET.Element) -> None:
    """Move what's in the other descriptions of the file to *desc*.

    exiftool writes one for each kind of field. Adobe's programs refuse a file with the same field in two of them.
    """
    about = f'{_RDF}about'
    for rdf in root.iter(f'{_RDF}RDF'):
        for other in rdf.findall(f'{_RDF}Description'):
            if other is not desc and other.get(about, '') == desc.get(about, ''):
                desc.attrib.update({key: value for key, value in other.attrib.items() if key not in desc.attrib})
                desc.extend(other)
                rdf.remove(other)


def _value(desc: ET.Element, ns_prefix: str, local: str) -> str:
    """Return a plain field. Lightroom writes those as attributes."""
    el = desc.find(f'{ns_prefix}{local}')
    return ((el.text or '') if el is not None else desc.get(f'{ns_prefix}{local}', '')).strip()


def _set_text(desc: ET.Element, ns_prefix: str, local: str, value: str) -> None:
    key = f'{ns_prefix}{local}'
    if key in desc.attrib:
        desc.set(key, value)
        return
    el = desc.find(key)
    if el is None:
        el = ET.SubElement(desc, key)
    el.text = value


def _set_bag(desc: ET.Element, ns_prefix: str, local: str, values: list) -> None:
    key = f'{ns_prefix}{local}'
    old = desc.find(key)
    if old is not None:
        desc.remove(old)
    el  = ET.SubElement(desc, key)
    bag = ET.SubElement(el, f'{_RDF}Bag')
    for v in values:
        li = ET.SubElement(bag, f'{_RDF}li')
        li.text = str(v)


def _bag_values(desc: ET.Element, ns_prefix: str, local: str) -> list[str]:
    """Return text values from an RDF Bag/Seq/Alt element."""
    element = desc.find(f'{ns_prefix}{local}')
    if element is None:
        return []
    collection = next(
        (element.find(f'{_RDF}{name}') for name in ('Bag', 'Seq', 'Alt')
         if element.find(f'{_RDF}{name}') is not None),
        None,
    )
    if collection is None:
        return []
    return [str(child.text).strip() for child in collection
            if child.text and child.text.strip()]


def _dedupe_text(values) -> list[str]:
    """Keep non-empty text in first-seen order, case-insensitively."""
    result = []
    seen = set()
    for value in values or []:
        text = str(value).strip()
        key = text.casefold()
        if text and key not in seen:
            seen.add(key)
            result.append(text)
    return result


def _remove_value(desc: ET.Element, ns_prefix: str, local: str) -> None:
    desc.attrib.pop(f'{ns_prefix}{local}', None)
    element = desc.find(f'{ns_prefix}{local}')
    if element is not None:
        desc.remove(element)


def _load_sidecar_root(sidecar: str) -> tuple[ET.Element, ET.Element]:
    """Load an XMP root and description, or start a new document when there's none.

    Raises UnreadableSidecar for one that's damaged, or that isn't XMP.
    """
    name = os.path.basename(sidecar)
    raw = b''
    if os.path.lexists(sidecar):
        try:
            with open(sidecar, 'rb') as handle:
                raw = _strip_xpacket(handle.read())
        except OSError as exc:
            raise UnreadableSidecar(f"{name} can't be opened") from exc
    if not raw:
        root = _build_fresh_root()
        return root, _find_desc(root)
    try:
        root = ET.fromstring(raw)
    except (ET.ParseError, ValueError, LookupError) as exc:
        raise UnreadableSidecar(f"{name} is damaged") from exc
    desc = _find_desc(root)
    if desc is None:
        raise UnreadableSidecar(f"{name} isn't an XMP file")
    _gather(root, desc)
    return root, desc


def _packet(root: ET.Element) -> bytes:
    """Return an XMP root as the contents of a sidecar."""
    _indent(root)
    return ("<?xpacket begin='\ufeff' id='W5M0MpCehiHzreSzNTczkc9d'?>\n"
            f"{ET.tostring(root, encoding='unicode')}\n<?xpacket end='w'?>").encode()


def _write_sidecar_root(sidecar: str, root: ET.Element) -> bool:
    """Atomically write an XMP root, retaining the original on failure."""
    try:
        payload = _packet(root)
        directory = os.path.dirname(sidecar) or '.'
        os.makedirs(directory, exist_ok=True)
        fd, temp_path = tempfile.mkstemp(
            prefix='.unifile-', suffix='.xmp.tmp', dir=directory)
        try:
            with os.fdopen(fd, 'wb') as f:
                f.write(payload)
            os.replace(temp_path, sidecar)
        finally:
            try:
                os.remove(temp_path)
            except OSError:
                pass
        return True
    except Exception:
        return False


def _describe(desc: ET.Element, category: str, tags: Iterable[str]) -> None:
    """Set the category and UniFile's tags. Keywords and a label from another app stay."""
    before = _value(desc, _UF, 'Category')
    tags = _dedupe_text(tags)
    ours = {before.casefold()}
    if tags:
        ours.update(value.casefold() for value in _bag_values(desc, _UF, 'Tags'))
        # Keep a UniFile-owned copy so later writes can replace only UniFile's
        # tags while preserving keywords authored by other applications.
        _set_bag(desc, _UF, 'Tags', tags)
    subjects = _dedupe_text([category, *tags, *(value for value in _bag_values(desc, _DC, 'subject')
                                                if value.casefold() not in ours)])
    if subjects:
        _set_bag(desc, _DC, 'subject', subjects)
    # Lightroom keeps its color labels here.
    if category and _value(desc, _XMP, 'Label') in ('', before):
        _set_text(desc, _XMP, 'Label', category)
    _set_text(desc, _UF, 'Category', category or '')
    # When the sidecar changed. CreateDate and ModifyDate are about the photo itself.
    _set_text(desc, _XMP, 'MetadataDate', _iso_now())


def sidecar_with(file_path: str, category: str, tags: Iterable[str] = ()) -> bytes:
    """Return what the sidecar of *file_path* holds once it has this category and these tags too.

    Nothing is written. Raises UnreadableSidecar when there's one that can't be read.
    """
    sidecar = _sidecar_path(file_path)
    if is_placeholder_file(sidecar):
        raise UnreadableSidecar(f"{os.path.basename(sidecar)} is only in the cloud")
    root, desc = _load_sidecar_root(sidecar)
    _describe(desc, category, [*_bag_values(desc, _UF, 'Tags'), *tags])
    return _packet(root)


@_false_if_unreadable
def write_sidecar(file_path: str,
                  category: str,
                  tags: list | None = None,
                  rating: int = 0,
                  flag: str = '') -> bool:
    """Write (or update) a .xmp sidecar next to *file_path*.

    Only UniFile-managed fields are written.  Third-party fields already in
    an existing sidecar are preserved.

    Returns True on success, False on any error.
    """
    sidecar = _sidecar_path(file_path)

    root, desc = _load_sidecar_root(sidecar)

    _describe(desc, category, tags or [])
    # xmp:Rating (skip 0 — "no rating" in XMP standard)
    if 0 < rating <= 5:
        _set_text(desc, _XMP, 'Rating', str(rating))
    if flag:
        _set_text(desc, _UF, 'Flag', flag)

    return _write_sidecar_root(sidecar, root)


def read_sidecar(file_path: str) -> dict:
    """Read UniFile-managed fields from a .xmp sidecar.

    Returns a dict with keys: category, rating, create_date, modify_date,
    tags (list), flag.  Missing fields are omitted.  Returns {} on error.
    """
    sidecar = _sidecar_path(file_path)
    if not os.path.isfile(sidecar):
        return {}
    try:
        _root, desc = _load_sidecar_root(sidecar)
    except UnreadableSidecar:
        return {}

    result: dict = {}

    # dc:subject → tags list
    subj_el = desc.find(f'{_DC}subject')
    if subj_el is not None:
        bag = subj_el.find(f'{_RDF}Bag')
        if bag is not None:
            result['tags'] = [li.text for li in bag if li.text]

    # xmp fields
    for local, key in [('Label', 'category'), ('Rating', 'rating'),
                       ('CreateDate', 'create_date'), ('ModifyDate', 'modify_date')]:
        if value := _value(desc, _XMP, local):
            result[key] = value

    # UniFile proprietary fields
    for local, key in [('Category', 'category'), ('Flag', 'flag')]:
        el = desc.find(f'{_UF}{local}')
        if el is not None and el.text:
            result[key] = el.text

    custom_fields = {}
    for element in desc:
        if not element.tag.startswith(_UF):
            continue
        local = element.tag[len(_UF):]
        if local.startswith('Field_'):
            # An empty element is an intentional clear marker. It prevents a
            # stale embedded EXIF value from reappearing after a sidecar edit.
            custom_fields[local[6:].lower()] = element.text or ''
    if custom_fields:
        result['fields'] = custom_fields

    return result


def read_sidecar_tags(file_path: str) -> list[str]:
    """Read interoperable XMP keyword tags from a file's adjacent sidecar.

    TagStudio stores tags as names in its library rather than defining an
    XMP sidecar schema.  UniFile therefore uses the standard ``dc:subject``
    bag, which is understood by common metadata tools, and keeps a private
    ``uf:Tags`` bag to distinguish UniFile-managed values when updating an
    existing sidecar.  Both bags are accepted on read so external keywords
    and UniFile tags coexist.
    """
    sidecar = _sidecar_path(file_path)
    if not os.path.isfile(sidecar) or is_placeholder_file(sidecar):
        return []
    try:
        _root, desc = _load_sidecar_root(sidecar)
    except UnreadableSidecar:
        return []
    subjects = _bag_values(desc, _DC, 'subject')
    category = _value(desc, _UF, 'Category') or _value(desc, _XMP, 'Label')
    if category:
        subjects = [value for value in subjects
                    if value.casefold() != category.casefold()]
    return _dedupe_text([*subjects, *_bag_values(desc, _UF, 'Tags')])


@_false_if_unreadable
def write_sidecar_tags(file_path: str, tags: list[str] | None = None) -> bool:
    """Merge UniFile tags into the adjacent XMP sidecar without data loss.

    The original file is never modified.  Existing ``dc:subject`` values
    outside the previous UniFile-managed set are preserved, while the
    current UniFile set is written to both standard keywords and ``uf:Tags``.
    Passing an empty list removes only the previously managed values.
    """
    sidecar = _sidecar_path(file_path)
    root, desc = _load_sidecar_root(sidecar)
    managed_before = set(
        value.casefold() for value in _bag_values(desc, _UF, 'Tags')
    )
    external_subjects = [
        value for value in _bag_values(desc, _DC, 'subject')
        if value.casefold() not in managed_before
    ]
    current_tags = _dedupe_text(tags)
    subjects = _dedupe_text([*external_subjects, *current_tags])
    if subjects:
        _set_bag(desc, _DC, 'subject', subjects)
    else:
        _remove_value(desc, _DC, 'subject')
    if current_tags:
        _set_bag(desc, _UF, 'Tags', current_tags)
    else:
        _remove_value(desc, _UF, 'Tags')
    _set_text(desc, _XMP, 'MetadataDate', _iso_now())
    return _write_sidecar_root(sidecar, root)


def _xmp_element_value(element: ET.Element) -> str:
    """Flatten a simple XMP text or RDF collection for editor display."""
    for collection_name in ('Bag', 'Seq', 'Alt'):
        collection = element.find(f'{_RDF}{collection_name}')
        if collection is not None:
            return '; '.join(
                (child.text or '').strip() for child in collection
                if child.text and child.text.strip()
            )
    return (element.text or '').strip()


def read_sidecar_fields(file_path: str) -> dict[str, str]:
    """Read all scalar and RDF collection fields from a UniFile sidecar.

    Keys are stable ``xmp:<namespace-prefix>:<local-name>`` values.  Unknown
    namespaces are represented by their URI, which keeps the viewer useful
    even when a sidecar was authored by another application.  ``Field_*``
    values use a canonical lower-case suffix so an edit updates the existing
    UniFile field instead of creating a case-variant duplicate.
    """
    sidecar = _sidecar_path(file_path)
    if not os.path.isfile(sidecar):
        return {}
    try:
        _root, desc = _load_sidecar_root(sidecar)
    except UnreadableSidecar:
        return {}

    prefix_by_uri = {uri: prefix for prefix, uri in _NS.items()}
    result: dict[str, str] = {}
    for element in desc:
        if not element.tag.startswith('{'):
            continue
        uri, local = element.tag[1:].split('}', 1)
        prefix = prefix_by_uri.get(uri, uri)
        if local.startswith('Field_'):
            local = 'Field_' + local[6:].lower()
        result[f'xmp:{prefix}:{local}'] = _xmp_element_value(element)

    for attribute, value in desc.attrib.items():
        if not attribute.startswith('{') or attribute.endswith('}about'):
            continue
        uri, local = attribute[1:].split('}', 1)
        prefix = prefix_by_uri.get(uri, uri)
        result[f'xmp:{prefix}:@{local}'] = str(value).strip()
    return result


@_false_if_unreadable
def write_sidecar_fields(file_path: str, fields: dict[str, object]) -> bool:
    """Update arbitrary existing XMP fields while preserving other metadata.

    The editor uses the stable keys returned by :func:`read_sidecar_fields`.
    Empty values remove an element or attribute.  New fields are limited to
    namespaces known by UniFile so an accidental typo cannot create arbitrary
    XML namespaces or mutate the source file.
    """
    if not isinstance(fields, dict):
        return False
    sidecar = _sidecar_path(file_path)
    root, desc = _load_sidecar_root(sidecar)
    uri_by_prefix = {prefix: uri for prefix, uri in _NS.items()}
    try:
        for raw_key, raw_value in fields.items():
            key = str(raw_key).strip()
            if not key.startswith('xmp:'):
                return False
            parts = key.split(':', 2)
            if len(parts) != 3 or parts[1] not in uri_by_prefix:
                return False
            prefix, local = parts[1], parts[2]
            value = '' if raw_value is None else str(raw_value).strip()
            if local.startswith('@'):
                attribute = f'{{{uri_by_prefix[prefix]}}}{local[1:]}'
                if value:
                    desc.set(attribute, value)
                else:
                    desc.attrib.pop(attribute, None)
                continue

            tag = f'{{{uri_by_prefix[prefix]}}}{local}'
            element = desc.find(tag)
            if not value:
                if element is not None:
                    desc.remove(element)
                continue
            had_collection = element is not None and any(
                element.find(f'{_RDF}{name}') is not None
                for name in ('Bag', 'Seq', 'Alt')
            )
            if prefix == 'dc' and local == 'subject':
                had_collection = True
            if had_collection:
                namespace = f'{{{uri_by_prefix[prefix]}}}'
                _set_bag(desc, namespace, local,
                         [part.strip() for part in re.split(r'[;,]', value)
                          if part.strip()])
            else:
                namespace = f'{{{uri_by_prefix[prefix]}}}'
                _set_text(desc, namespace, local, value)
        _set_text(desc, _XMP, 'MetadataDate', _iso_now())
        return _write_sidecar_root(sidecar, root)
    except Exception:
        return False


@_false_if_unreadable
def write_editable_fields(file_path: str, fields: dict[str, object]) -> bool:
    """Update UniFile-managed batch-editor fields in the XMP sidecar.

    The original file is never modified. Empty values remove the managed
    field, which makes an undo operation able to restore a previously absent
    value. Unknown fields are stored under the UniFile namespace so they can
    safely accompany RAW and other formats without damaging embedded metadata.
    """
    sidecar = _sidecar_path(file_path)
    root, desc = _load_sidecar_root(sidecar)

    for field, raw_value in fields.items():
        key = str(field).strip().lower()
        if isinstance(raw_value, list | tuple | set):
            value = '; '.join(str(item).strip() for item in raw_value if str(item).strip())
        else:
            value = '' if raw_value is None else str(raw_value).strip()

        custom_local = 'Field_' + re.sub(
            r'[^A-Za-z0-9_]+', '_', key).strip('_')
        _set_text(desc, _UF, custom_local, value)

        if key == 'keywords':
            values = [part.strip() for part in re.split(r'[;,]', value) if part.strip()]
            if values:
                _set_bag(desc, _DC, 'subject', values)
            else:
                _remove_value(desc, _DC, 'subject')
            continue
        if key == 'category':
            if value:
                _set_text(desc, _UF, 'Category', value)
                _set_text(desc, _XMP, 'Label', value)
            else:
                _remove_value(desc, _UF, 'Category')
                _remove_value(desc, _XMP, 'Label')
            continue
        if key == 'rating':
            if value:
                _set_text(desc, _XMP, 'Rating', value)
            else:
                _remove_value(desc, _XMP, 'Rating')
            continue
        if key == 'flag':
            if value:
                _set_text(desc, _UF, 'Flag', value)
            else:
                _remove_value(desc, _UF, 'Flag')
            continue

    _set_text(desc, _XMP, 'MetadataDate', _iso_now())
    return _write_sidecar_root(sidecar, root)
