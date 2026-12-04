"""Build the local Kodi add-on ZIP using only the runtime allowlist."""

from pathlib import Path
import xml.etree.ElementTree as ET
from zipfile import ZipFile, ZipInfo


ROOT = Path(__file__).resolve().parent
ADDON = ROOT / "kodi_addon"
ADDON_ID = "service.mooviiptv"
RUNTIME = {
    "addon.xml": ADDON / "addon.xml",
    "service.py": ADDON / "service.py",
    "account.py": ADDON / "account.py",
    "account_store.py": ADDON / "account_store.py",
    "provider_origin.py": ADDON / "provider_origin.py",
    "resources/settings.xml": ADDON / "resources/settings.xml",
    "resources/language/resource.language.en_gb/strings.po":
        ADDON / "resources/language/resource.language.en_gb/strings.po",
    "moovi_api.py": ROOT / "moovi_api.py",
    "moovi_bridge.py": ROOT / "moovi_bridge.py",
}


def build(output_dir):
    manifest = ET.parse(RUNTIME["addon.xml"]).getroot()
    if manifest.get("id") != ADDON_ID:
        raise ValueError("Unexpected add-on ID")
    output_dir.mkdir(parents=True, exist_ok=True)
    artifact = output_dir / f"{ADDON_ID}-{manifest.get('version')}.zip"
    with ZipFile(artifact, "w") as archive:
        folder = ZipInfo(ADDON_ID + "/")
        folder.external_attr = (0o40755 << 16) | 0x10
        archive.writestr(folder, b"")
        for name, source in sorted(RUNTIME.items()):
            entry = ZipInfo(f"{ADDON_ID}/{name}")
            entry.external_attr = 0o100644 << 16
            archive.writestr(entry, source.read_bytes())
    return artifact


if __name__ == "__main__":
    print(build(ROOT / "dist"))
