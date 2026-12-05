"""Integration, apps and web app share one version number."""

import json
from pathlib import Path
import re

ROOT = Path(__file__).parents[1]


def test_one_version_everywhere():
    integration = json.loads((ROOT / "custom_components/bieralarm/manifest.json").read_text(encoding="utf-8"))["version"]
    apps = re.search(r"^version = (\S+)$", (ROOT / "android/buildozer.spec").read_text(encoding="utf-8"), re.M).group(1)
    web = re.search(r'const VERSION = "bieralarm-([^"]+)"', (ROOT / "pwa/site/sw.js").read_text(encoding="utf-8")).group(1)
    assert integration == apps == web, f"Integration {integration}, Apps {apps}, Web-App {web}"
