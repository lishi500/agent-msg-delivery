#!/usr/bin/env python3
"""Pack the Perplexity plugin into a ZIP file, which the user uploads in Perplexity (Plugins > add a custom one).

    python3 hosts/perplexity/install.py [--out FILE]

Perplexity keeps plugins in the account, so there is no folder on this computer to install it into.
"""
import argparse
import json
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
PLUGIN = HERE / 'agent-msg-delivery'


def pack(out):
    json.loads((PLUGIN / 'plugin.json').read_text(encoding='utf-8'))
    out = Path(out).expanduser().resolve()
    with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as z:
        for path in sorted(p for p in PLUGIN.rglob('*') if p.is_file()):
            z.write(path, path.relative_to(PLUGIN).as_posix())
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--out', default='agent-msg-delivery-perplexity.zip')
    out = pack(parser.parse_args().out)
    print('plugin: %s' % out)
    print('In Perplexity: Plugins > the button for custom ones > upload this file. Next steps: hosts/perplexity/README.md')


if __name__ == '__main__':
    main()
