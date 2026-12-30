import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SDK = ROOT / "packaging" / "aether-vault-plugin-sdk"
for folder in (SDK, SDK / "template"):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))
