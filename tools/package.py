"""Build a deterministic, source-only Python zipapp. Run from a clean checkout."""
from pathlib import Path
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parents[1]


def build(output):
    def put(name, raw):
        entry = ZipInfo(name, (2026, 1, 1, 0, 0, 0))
        entry.external_attr = 0o644 << 16
        archive.writestr(entry, raw.replace(b"\r\n", b"\n"), compress_type=ZIP_DEFLATED)

    with ZipFile(output, "w") as archive:
        put("__main__.py", b"from spool.__main__ import main\nmain()\n")
        for module in sorted((ROOT / "spool").glob("*.py")):
            put("spool/" + module.name, module.read_bytes())
        for example in sorted((ROOT / "examples").glob("*.oui")):
            put("spool/examples/" + example.name, example.read_bytes())


if __name__ == "__main__":
    build(ROOT / "Spool.pyz")
