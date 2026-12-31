"""Build a closed, CRC-verified ZIP before exposing its final filename."""
from pathlib import Path
import argparse,hashlib,os,tempfile,zipfile
ROOT=Path(__file__).resolve().parents[1]
EXCLUDE={'node_modules','__pycache__','.git','.venv','.pytest_cache','.ruff_cache','data','output','mail','profiles','private','.mypy_cache'}


def package(destination):
    destination=destination.resolve();destination.parent.mkdir(parents=True,exist_ok=True)
    private = [Path(os.environ[key]).resolve() for key in
               ("CTRLTEA_DATA_DIR", "CTRLTEA_PROFILE_DIR", "CTRLTEA_MAIL_SINK")
               if os.environ.get(key)]
    paths = []
    for path in sorted(ROOT.rglob("*")):
        relative = path.relative_to(ROOT)
        if not path.is_file() or path.is_symlink() or path.resolve() == destination:
            continue
        if any(path.resolve().is_relative_to(root) for root in private):
            continue
        if any(x in EXCLUDE or x.endswith(".egg-info") or
               (x.startswith(".") and x not in {".gitignore", ".env.example"})
               for x in relative.parts):
            continue
        if path.suffix.lower() in {".pyc", ".tsbuildinfo", ".db", ".dump", ".eml", ".log"} or ".sqlite" in path.name.lower():
            continue
        paths.append(path)
    with tempfile.NamedTemporaryFile(dir=destination.parent,prefix='ct-release-',suffix='.partial',delete=False)as f:temporary=Path(f.name)
    try:
        with zipfile.ZipFile(temporary,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=6)as archive:
            for path in paths:archive.write(path,str(Path('ctrltea-studio')/path.relative_to(ROOT)))
        with zipfile.ZipFile(temporary)as archive:
            assert archive.testzip() is None
            assert 'ctrltea-studio/frontend/dist/index.html'in archive.namelist()
            assert 'ctrltea-studio/backend/ctrltea/pdf_math.py'in archive.namelist()
        with temporary.open('rb')as f:os.fsync(f.fileno())
        os.replace(temporary,destination)
        digest=hashlib.sha256(destination.read_bytes()).hexdigest()
        return {'path':str(destination),'files':len(paths),'bytes':destination.stat().st_size,'sha256':digest}
    finally:temporary.unlink(missing_ok=True)

if __name__=='__main__':
    import json
    p=argparse.ArgumentParser();p.add_argument('output',type=Path);args=p.parse_args()
    print(json.dumps(package(args.output),indent=2))
