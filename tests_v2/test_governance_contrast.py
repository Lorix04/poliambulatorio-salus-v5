"""WCAG 2.2 AA: ordinary secondary Governance text on white surfaces."""
from pathlib import Path
import re

CSS = Path(__file__).resolve().parents[1] / 'frontend/v2/styles/governance.css'
SELECTORS = ['.gov-request', '.gov-list-footer', '.gov-scope-note']

def luminance(color):
    channels = [int(color[i:i+2], 16) / 255 for i in (1, 3, 5)]
    linear = [c/12.92 if c <= 0.04045 else ((c + .055)/1.055)**2.4 for c in channels]
    return sum(c*w for c,w in zip(linear, [.2126,.7152,.0722]))

def test_governance_contrast():
    stylesheet = CSS.read_text(encoding='utf-8')
    failures=[]
    for selector in SELECTORS:
        match = re.search(re.escape(selector) + r'\s*\{([^}]*)\}',stylesheet)
        assert match, f'Manca il selettore {selector}'
        color = re.search(r'\bcolor\s*:\s*(#[\da-fA-F]{6})',match.group(1))
        assert color, f'Manca il colore {selector}'
        ratio = 1.05/(luminance(color.group(1))+.05)
        if ratio < 4.5:
            failures.append(f'{selector}: {color.group(1)} contrasto {ratio:.2f}:1 < 4.5:1')
    assert not failures, '\n'.join(failures)

if __name__ == '__main__':
    test_governance_contrast()
    print('WCAG contrast check PASS')
