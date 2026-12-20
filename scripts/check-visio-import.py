#!/usr/bin/env python3
"""Validate an exported VSDX and open it with an independent installed reader.

Usage: python scripts/check-visio-import.py drawing.vsdx --minimum-texts 48
Runs without application/database access; all reader files stay in a temp folder.
"""
from __future__ import annotations
import argparse
import math
from pathlib import Path
import posixpath
import re
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET
import zipfile

V = '{http://schemas.microsoft.com/office/visio/2012/main}'
R = '{http://schemas.openxmlformats.org/officeDocument/2006/relationships}'


def validate_package(path: Path) -> dict:
    with zipfile.ZipFile(path) as archive:
        names = set(archive.namelist())
        trees = {name: ET.fromstring(archive.read(name)) for name in names if name.endswith(('.xml', '.rels'))}
        for name, tree in trees.items():
            if name.endswith('.rels'):
                base = '' if name == '_rels/.rels' else name.rsplit('/_rels/', 1)[0]
                for rel in tree:
                    assert rel.get('TargetMode') != 'External', 'Unexpected external relationship'
                    target = posixpath.normpath(posixpath.join(base, rel.attrib['Target']))
                    assert target in names, f'Missing relationship target {target}'
        pages = trees['visio/pages/pages.xml']
        page = pages.find(V + 'Page')
        assert page is not None and page.find(V + 'Rel') is not None, 'Page lacks Rel child'
        assert page.find(V + 'Rel').get(R + 'id') == 'rId1'
        assert page.find(V + 'PageSheet') is not None, 'PageSheet belongs in pages.xml'
        contents = trees['visio/pages/page1.xml']
        assert all(c.tag in [V + 'Shapes', V + 'Connects'] for c in contents), 'Invalid PageContents child'
        document = trees['visio/document.xml']
        assert document.find(V + 'Pages') is None, 'Document must reference pages through its relationships'
        for font in document.findall('.//' + V + 'FaceName'):
            assert font.get('NameU') and set(font.attrib) <= {'NameU', 'UnicodeRanges', 'CharSets', 'Panos', 'Flags'}
        shapes = contents.findall('.//' + V + 'Shape')
        ids = {s.get('ID'): s for s in shapes}
        assert len(ids) == len(shapes), 'Duplicate shape IDs'
        assert all(s.get('OneD') is None for s in shapes), 'OneD is not a Shape attribute'
        numeric = {'PinX', 'PinY', 'Width', 'Height', 'LocPinX', 'LocPinY', 'Angle', 'BeginX', 'BeginY', 'EndX', 'EndY', 'PageWidth', 'PageHeight', 'Size', 'X', 'Y', 'A', 'B', 'C', 'D'}
        for tree in trees.values():
            for c in tree.iter(V + 'Cell'):
                if c.get('N') in numeric:
                    assert math.isfinite(float(c.attrib['V'])), f'Invalid cached value: {c.attrib}'
        connects = contents.findall('./' + V + 'Connects/' + V + 'Connect')
        for c in connects:
            origin, target = ids[c.attrib['FromSheet']], ids[c.attrib['ToSheet']]
            ix = int(re.fullmatch(r'Connections.X(\d+)', c.attrib['ToCell']).group(1)) - 1
            assert target.find(f'./{V}Section[@N="Connection"]/{V}Row[@IX="{ix}"]') is not None
            endpoint = origin.find(f'./{V}Cell[@N="{c.attrib["FromCell"]}"]')
            assert 'PAR(PNT(Sheet.' in endpoint.attrib['F'], 'Endpoint lacks live glue formula'
            assert origin.find(f'./{V}Cell[@N="{"BegTrigger" if c.attrib["FromCell"] == "BeginX" else "EndTrigger"}"]') is not None
        return {'shapes': len(shapes), 'connections': len(connects)}


def check_import(path: Path, minimum_texts: int = 1) -> dict:
    result = validate_package(path)
    reader = shutil.which('libreoffice')
    if not reader:
        raise RuntimeError('LibreOffice is required for the Visio import acceptance check')
    with tempfile.TemporaryDirectory(prefix='visio-check-') as directory:
        work = Path(directory)
        subprocess.run([reader, f'-env:UserInstallation={(work / "profile").as_uri()}', '--headless', '--convert-to', 'svg', '--outdir', str(work), str(path.resolve())], check=True, capture_output=True, timeout=45)
        rendered = work / (path.stem + '.svg')
        assert rendered.exists(), 'Reader did not produce a drawing'
        svg = ET.parse(rendered).getroot()
        texts = svg.findall('.//{http://www.w3.org/2000/svg}text')
        assert len(texts) >= minimum_texts, f'Blank/incomplete import: {len(texts)} text objects, expected at least {minimum_texts}'
        # Definitions contain paths even on blank pages; inspect the actual rendered page.
        pages = [e for e in svg.iter() if e.get('class') == 'Page']
        assert pages and any(len(p) for p in pages), 'Blank imported page'
        result['rendered_texts'] = len(texts)
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('file', type=Path)
    parser.add_argument('--minimum-texts', type=int, default=1)
    args = parser.parse_args()
    print(check_import(args.file, args.minimum_texts))
