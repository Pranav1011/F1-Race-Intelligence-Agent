"""Produce an offline circuit and tool inspector from the app's actual inputs."""
import ast
import json
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
CHAT = HERE.parent / 'components/chat'


def snapshot():
    maps = json.loads((CHAT / 'circuits.json').read_text())
    preview = (CHAT / 'LapPreview.tsx').read_text()
    for name, raw in re.findall(r'name: "(\w+)" as const,\s*speeds: (\[.*?\n    \])', preview, re.S):
        series = ast.literal_eval(raw)
        if not series or series[0][0] != 0 or any(b[0] <= a[0] for a,b in zip(series,series[1:])):
            raise ValueError(f'Non-increasing distances on {name}')
        maps[name]['speeds'] = series
    if not all('speeds' in circuit for circuit in maps.values()):
        raise ValueError('Circuit and speed profiles do not match')
    source = ast.parse((ROOT / 'backend/agent/tools/consolidated_tools.py').read_text())
    groups = dict(RACE='race_analysis', DRIVER='driver_stat', STANDINGS='standings',
                  COMPARE='compare', WHATIF='whatif')
    routes = {}
    for node in source.body:
        if isinstance(node, ast.Assign) and (key := getattr(node.targets[0], 'id', '')) in groups:
            for metric in ast.literal_eval(node.value.slice):
                if metric in routes:
                    raise ValueError(f'Ambiguous tool {metric}')
                routes[metric] = groups[key]
    if set(routes.values()) != set(groups.values()):
        raise ValueError('Missing dispatcher')
    budget = json.loads((ROOT / 'backend/eval/results/consolidation.json').read_text())
    return dict(tracks=maps, routes=routes, budget=budget)


if __name__ == '__main__':
    html = (HERE / 'template.html').read_text()
    payload = json.dumps(snapshot(), allow_nan=False).replace('<', r'\u003c')
    license_text = (HERE.parent / 'public/circuit-license.txt').read_text()
    (HERE / 'race.html').write_text(html.replace('/*SNAPSHOT*/', payload) + '\n<!--' + license_text + '-->')
