# PyInstaller recipe for the Windows package of the Elasticsearch plugin.
# Build (inside elasticsearch/windows):  pyinstaller elasticsearch.spec --clean --noconfirm
import os

# 1. Start from the shared plugin source (one folder up) and find all its imports.
a = Analysis(
    [os.path.join(SPECPATH, '..', 'elasticsearch.py')],
    pathex=[],
    binaries=[],
    datas=[],
    hiddenimports=[],
    hookspath=[],
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)

# 2. Pack the Python modules together.
pyz = PYZ(a.pure)

# 3. Build ONE executable containing Python + modules + the script.
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='elasticsearch',   # -> dist/elasticsearch.exe
    console=True,           # required: the agent reads the printed JSON
    upx=False,              # fewer antivirus false positives
    debug=False,
    strip=False,
    runtime_tmpdir=None,
)