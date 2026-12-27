"""Create a portable TCG Manager package with a fresh, empty database."""

import argparse
from contextlib import closing
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import zipfile

import tcg


ROOT = Path(__file__).resolve().parent
SOURCE_FILES = (
    ".gitignore", "README.md", "CHANGELOG.md", "schema.sql",
    "tcg.py", "gui.py", "catalog.py", "organizer.py", "deck_validation.py",
    "commerce.py", "deck_builder.py", "deck_optimizer.py", "pricing.py",
    "match_simulator.py", "simulator_effects.py", "import_formats.py", "build_distribution.py",
    "web/index.html", "web/app.js", "web/app.css",
)


def build_distribution(output):
    output = Path(output).resolve()
    if output.exists():
        raise FileExistsError(f"El archivo ya existe: {output}")
    prefix = f"tcg-manager-v{tcg.VERSION}"
    sources = [ROOT / name for name in SOURCE_FILES]
    sources.extend(sorted((ROOT / "tests").glob("test_*.py")))

    with TemporaryDirectory(prefix="tcg-distribution-") as folder:
        temporary = Path(folder)
        database = temporary / "tcg.sqlite3"
        with closing(tcg.connect(database)) as db:
            tables = db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")
            for (name,) in tables:
                if name in {"games", "schema_version"}:
                    continue
                quoted = '"' + name.replace('"', '""') + '"'
                if db.execute(f"SELECT 1 FROM {quoted} LIMIT 1").fetchone():
                    raise RuntimeError(f"La base inicial contiene datos en {name}.")
            if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise RuntimeError("La base inicial no supera la verificación de integridad.")

        package = temporary / "distribution.zip"
        with zipfile.ZipFile(package, "w", zipfile.ZIP_DEFLATED) as archive:
            for source in sources:
                if not source.resolve().is_relative_to(ROOT):
                    raise ValueError(f"Archivo de código fuera del proyecto: {source}")
                archive.write(source, f"{prefix}/{source.relative_to(ROOT).as_posix()}")
            archive.write(database, f"{prefix}/data/tcg.sqlite3")
        with zipfile.ZipFile(package) as archive:
            damaged = archive.testzip()
            if damaged:
                raise RuntimeError(f"Archivo dañado en el paquete: {damaged}")

        output.parent.mkdir(parents=True, exist_ok=True)
        with package.open("rb") as source, output.open("xb") as destination:
            shutil.copyfileobj(source, destination)
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "dist" / f"tcg-manager-v{tcg.VERSION}-compartir.zip")
    args = parser.parse_args()
    print(f"Distribución creada: {build_distribution(args.output)}")


if __name__ == "__main__":
    main()
