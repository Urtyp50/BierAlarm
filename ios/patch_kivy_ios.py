"""Make kivy-ios work with current Xcode: iOS 15 as the minimum version everywhere.

Xcode 16+ refuses the old deployment targets (8.0 / 9.0) that kivy-ios still uses.
Run once after 'pip install kivy-ios': python ios/patch_kivy_ios.py
"""

from pathlib import Path
import re

import kivy_ios

MIN_IOS = "15.0"
root = Path(kivy_ios.__file__).parent

toolchain = root / "toolchain.py"
text = toolchain.read_text()
text = re.sub(r"(-mios(?:-simulator)?-version-min=|-miphone(?:os|simulator)-version-min=)\d+\.\d+", rf"\g<1>{MIN_IOS}", text)
toolchain.write_text(text)

patched = 0
for recipe in root.glob("recipes/*/__init__.py"):
    text = recipe.read_text()
    new = re.sub(
        r'(sh\.xcodebuild,(?:\s*"archive",)?)(?!\s*"IPHONEOS_DEPLOYMENT_TARGET)',
        rf'\1 "IPHONEOS_DEPLOYMENT_TARGET={MIN_IOS}",',
        text,
    )
    new = re.sub(r"version-min=\d+\.\d+", f"version-min={MIN_IOS}", new)
    if new != text:
        recipe.write_text(new)
        patched += 1
print(f"kivy-ios: iOS {MIN_IOS} in toolchain.py and {patched} recipes")
