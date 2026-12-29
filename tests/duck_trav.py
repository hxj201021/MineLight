import os, sys, io, tempfile, shutil
SRC = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, SRC)
from minelight import modpack

class FakeArchive:
    def __init__(self, names): self.names = names
    def namelist(self): return self.names
    def open(self, name): return io.BytesIO(b"BAD")

base = os.path.join(tempfile.gettempdir(), "duck_trav")
shutil.rmtree(base, ignore_errors=True)
target = os.path.join(base, "a", "b", "game")
os.makedirs(target)

tests = [
    r"overrides/..\..\..\PWNED_bs.txt",
    r"overrides/sub\..\..\PWNED2.txt",
    "overrides/C:/PWNED_abs.txt",
    "overrides//..//..//PWNED3.txt",
]
for i, name in enumerate(tests):
    t = target
    try:
        n = modpack._safe_extract(FakeArchive([name]), "overrides/", t)
        print(f"[{i}] {name!r:45} -> 写入 {n} 个")
    except Exception as e:
        print(f"[{i}] {name!r:45} -> 抛错 {type(e).__name__}: {e}")

hits = []
for root, dirs, files in os.walk(base):
    for f in files:
        hits.append(os.path.relpath(os.path.join(root, f), base))
print("\nbase 内所有文件:", hits)
print("C:/PWNED_abs.txt 存在:", os.path.exists("C:/PWNED_abs.txt"))
shutil.rmtree(base, ignore_errors=True)
