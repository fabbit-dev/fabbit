"""Inventory every native KiCad sheet and classify the raw ERC results."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
from xml.etree import ElementTree as ET

from netlist import Netlist


def audit(native, erc_file):
    tree = ET.parse(native)
    netlist = Netlist(native)
    sheets = tree.findall('design/sheet')
    components = tree.findall('components/comp')
    nets = tree.findall('nets/net')
    for kind, objects, attribute in (('sheet', sheets, 'name'), ('reference', components, 'ref'),
                                     ('net', nets, 'name')):
        names = [obj.attrib[attribute] for obj in objects]
        if len(names) != len(set(names)):
            raise ValueError(f'{native}: duplicate {kind}')
    parts_by_sheet = Counter(part.sheet for part in netlist.parts.values())
    netlists_by_sheet = Counter(sheet for _, links in netlist.links() for sheet in links)
    if parts_by_sheet.keys() - set(netlist.sheets):
        raise ValueError(f'{native}: component sheet missing from hierarchy')

    erc = json.loads(erc_file.read_text())
    root_uuid, = (row['uuid_path'] for row in erc['sheets'] if row['path'] == '/')
    erc_sheets = {row['uuid_path'].removeprefix(root_uuid) or '/': row for row in erc['sheets']}
    netlist_sheet_ids = {row.attrib['tstamps'].rstrip('/') or '/' for row in sheets}
    if len(erc_sheets) != len(erc['sheets']) or netlist_sheet_ids != erc_sheets.keys():
        raise ValueError(f'{native}: ERC and netlist cover different sheet instances')

    inventory = []
    for row in sheets:
        name = row.attrib['name']
        raw = erc_sheets[row.attrib['tstamps'].rstrip('/') or '/']
        if name != raw['path']:
            raise ValueError(f'{native}: ERC sheet name disagrees with netlist at {name}')
        violations = raw['violations']
        inventory.append({'sheet': name, 'file': row.findtext('title_block/source'), 'components': parts_by_sheet[name],
                          'incident_nets': netlists_by_sheet[name],
                          'active': dict(Counter(v['severity'] for v in violations if not v.get('excluded'))),
                          'excluded': dict(Counter(v['type'] for v in violations if v.get('excluded')))})

    fitted_pins = Counter()
    for network, links in netlist.links():
        fitted_pins[network] = sum(not p['dnp'] for group in links.values() for p in group)
    # KiCad generates these names for disconnected pins, including explicit NC pins.
    unconnected = {name for name in fitted_pins if name.startswith('unconnected-(') or '/unconnected-(' in name}
    singleton_candidates = [name for name, count in fitted_pins.items()
                            if count == 1 and name not in unconnected]
    return {'native_sha256': sha256(native.read_bytes()).hexdigest(), 'sheets': inventory,
            'components': len(netlist.parts), 'dnp': sum(p.dnp for p in netlist.parts.values()),
            'nets': len(netlist.nets), 'pins': len(netlist.pins),
            'fitted_singleton_candidates': sorted(singleton_candidates),
            'generated_unconnected_nets': len(unconnected)}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('native', type=Path)
    parser.add_argument('erc', type=Path)
    args = parser.parse_args()
    result = audit(args.native, args.erc)
    print(json.dumps(result, indent=2, ensure_ascii=False))
    raise SystemExit(int(any(s['active'] for s in result['sheets'])))
