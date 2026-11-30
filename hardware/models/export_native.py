"""Export native Mainboard, Analog and Kelvin XMLs through KiCad MCP Pro."""

import argparse
import asyncio
from hashlib import sha256
import json
from pathlib import Path
import shutil

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parents[2]
PROJECTS = {
    'main': ROOT / 'hardware/mainboard/fabbit_mainboard.kicad_sch',
    'analog': ROOT / 'hardware/analog-module/fabbit_analog/fabbit_analog.kicad_sch',
    'kelvin': ROOT / 'hardware/analog-module/dmm-kelvin/dmm-low-r-daughter.kicad_sch',
}


async def call(session, name, arguments=None):
    response = await session.call_tool(name, arguments or {})
    raw = (response.structured_content or {}).get('result')
    if response.is_error:
        raise RuntimeError(f'{name}: {response.content[0].text}')
    return raw if raw is not None else response.content[0].text


def sources(path):
    folder = path.parent
    return [*folder.glob('*.kicad_sch'), *folder.glob('*.kicad_pro'),
            *folder.glob('sym-lib-table'), *folder.glob('fp-lib-table'),
            *(folder / 'symbols').rglob('*.kicad_sym')]


def fingerprints(paths):
    return {str(path.relative_to(ROOT)): sha256(path.read_bytes()).hexdigest() for path in sorted(paths)}


async def export(launcher, out):
    before = fingerprints({path for schematic in PROJECTS.values() for path in sources(schematic)})
    log = {}
    out.mkdir(parents=True, exist_ok=True)
    params = StdioServerParameters(command=str(launcher), cwd=str(ROOT))
    async with stdio_client(params) as streams:
        async with ClientSession(*streams) as session:
            await session.initialize()
            log['server'] = await call(session, 'kicad_get_server_info')
            log['version'] = await call(session, 'kicad_get_version')
            log['starting_project'] = await call(session, 'kicad_get_project_info')
            for key, schematic in PROJECTS.items():
                destination = out / key
                destination.mkdir(exist_ok=True)
                paths = {'project_dir': str(schematic.parent), 'sch_file': str(schematic),
                         'output_dir': str(destination)}
                log[key] = await call(session, 'kicad_set_project', paths)
                log[f'{key}_export'] = await call(session, 'export_sch_python_bom')
                native = destination / 'bom/bom.xml'
                shutil.copy2(native, out / f'{key}.xml')
    if before != fingerprints({path for schematic in PROJECTS.values() for path in sources(schematic)}):
        raise RuntimeError('Project files changed while KiCad was exporting. Repeat the export.')
    log['schematic_sources_sha256'] = before
    log['netlist_sha256'] = {key: sha256((out / f'{key}.xml').read_bytes()).hexdigest() for key in PROJECTS}
    (out / 'provenance.json').write_text(json.dumps(log, indent=2, ensure_ascii=False) + '\n')
    print(out / 'provenance.json')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--launcher', required=True, type=Path)
    parser.add_argument('--out', required=True, type=Path)
    args = parser.parse_args()
    asyncio.run(export(args.launcher.resolve(), args.out.resolve()))
