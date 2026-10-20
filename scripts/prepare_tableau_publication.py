"""Make the reviewed Tableau workbooks portable without changing aggregate values."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
import xml.etree.ElementTree as ET
from zipfile import ZipFile, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parents[1]
DASH = ROOT / 'dashboard'
SOURCES = ('volume_composition', 'closure_curves', 'closure_metrics',
           'comparison_metrics', 'borough_rates_quality', 'quality_summary')


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def portable_xml(data: bytes, packaged: bool) -> bytes:
    text = data.decode('utf-8')
    for match in list(re.finditer(r'\b(directory|dbname)=("[^\"]*"|\x27[^\x27]*\x27)', text))[::-1]:
        field, quoted = match.groups()
        path = quoted[1:-1]
        if not path.startswith(('/', 'C:\\')):
            continue
        if field == 'directory':
            relative = 'Data' if packaged else 'data'
        else:
            stem = Path(path).stem
            if stem not in SOURCES or Path(path).suffix != '.hyper':
                raise ValueError('Unexpected absolute database reference')
            relative = ('Data' if packaged else 'data') + '/extracts/' + stem + '.hyper'
        replacement = field + '=' + quoted[0] + relative + quoted[0]
        text = text[:match.start()] + replacement + text[match.end():]
    assert not re.search(r'/(Users|home)/', text)
    root = ET.fromstring(text)
    assert len(root.findall('.//extract/connection')) == 6
    return text.encode('utf-8')


def main() -> None:
    twb = DASH / 'CivicLens.twb'
    twbx = DASH / 'CivicLens.twbx'
    old_twb = twb.read_bytes()
    old_package = twbx.read_bytes()
    with ZipFile(twbx) as z:
        contents = {name: z.read(name) for name in z.namelist()}
    old_extracts = {name: digest(data) for name, data in contents.items() if name.endswith('.hyper')}
    assert len(old_extracts) == 6
    for name in contents:
        if name.endswith('.twb'):
            contents[name] = portable_xml(contents[name], packaged=True)
    aggregate_hashes = {}
    for stem in SOURCES:
        csv_bytes = (DASH / 'data' / (stem + '.csv')).read_bytes()
        local_extract = (DASH / 'data/extracts' / (stem + '.hyper')).read_bytes()
        assert old_extracts['Data/extracts/' + stem + '.hyper'] == digest(local_extract)
        contents['Data/' + stem + '.csv'] = csv_bytes
        aggregate_hashes[stem + '.csv'] = digest(csv_bytes)
    twb.write_bytes(portable_xml(old_twb, packaged=False))
    temporary = twbx.with_suffix('.publication.tmp')
    with ZipFile(temporary, 'w', ZIP_DEFLATED) as z:
        for name, data in contents.items():
            z.writestr(name, data)
    with ZipFile(temporary) as z:
        assert z.testzip() is None
        assert old_extracts == {name: digest(z.read(name)) for name in z.namelist() if name.endswith('.hyper')}
        for stem in SOURCES:
            assert digest(z.read('Data/' + stem + '.csv')) == aggregate_hashes[stem + '.csv']
    temporary.replace(twbx)
    record = {
        'date': '2026-10-20', 'status': 'PASS',
        'changes': 'Relative workbook paths and six reviewed aggregate CSVs bundled for refresh; no analysis recomputation',
        'original_twb_sha256': digest(old_twb), 'original_twbx_sha256': digest(old_package),
        'portable_twb_sha256': digest(twb.read_bytes()), 'portable_twbx_sha256': digest(twbx.read_bytes()),
        'extract_bytes_unchanged': old_extracts, 'aggregate_csv_sha256': aggregate_hashes,
        'ui_preview': 'Original Tableau render retained; no new UI render asserted for this path-only publication preparation',
    }
    (ROOT / 'artifacts/tableau_publication_inspection.json').write_text(json.dumps(record, indent=2) + '\n')
    print('Portable Tableau package verified: six unchanged extracts and six reviewed aggregate CSVs')


if __name__ == '__main__':
    main()
