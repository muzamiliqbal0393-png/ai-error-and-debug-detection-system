import urllib.request, re, os, subprocess, lzma, tarfile, io, sys
from pathlib import Path

UA={"User-Agent":"Mozilla/5.0"}; BASE="http://deb.debian.org/debian/pool/main"
# Was hard-coded to /home/user/browser, which is only correct when the checkout is the workspace
# root. Resolve from this file instead, so the script works wherever the repo is cloned.
BROWSER = Path(__file__).resolve().parents[1] / "browser"
BROWSER.mkdir(parents=True, exist_ok=True)
root = str(BROWSER / "libroot")
CHROME = BROWSER / "chrome-headless-shell-linux64" / "chrome-headless-shell"
def satisfied():
    env = dict(os.environ, LD_LIBRARY_PATH=f"{root}/usr/lib/x86_64-linux-gnu:{root}/lib/x86_64-linux-gnu")
    proc = subprocess.run([str(CHROME),"--version"],
                          capture_output=True, text=True, env=env)
    return proc.returncode, (proc.stdout+proc.stderr).strip()
code, msg = satisfied()
print("current:", code, msg[:110])
if code == 0:
    sys.exit(0)
missing = re.search(r"error while loading shared libraries: ([\w.+-]+)", msg)
if not missing:
    print("no library name parsed"); sys.exit(1)
lib = missing.group(1)
print("missing:", lib)
# map library -> debian source package guesses
guesses = {
 "libxkbcommon.so.0": ("libx","libxkbcommon"), "libglib-2.0.so.0": ("g","glib2.0"),
 "libgtk-3.so.0": ("g","gtk+3.0"), "libpango-1.0.so.0": ("p","pango1.0"),
 "libgbm.so.1": ("m","mesa"), "libxext.so.6": ("libx","libxext"), "libxi.so.6": ("libx","libxi"),
 "libatk-1.0.so.0": ("a","atk1.0"), "libatspi.so.0": ("a","at-spi2-core"),
 "libatk-bridge-2.0.so.0": ("a","at-spi2-atk"), "libcairo.so.2": ("c","cairo"),
 "libdbus-1.so.3": ("d","dbus"), "libdrm.so.2": ("libd","libdrm"),
 "libxcomposite.so.1": ("libx","libxcomposite"), "libxdamage.so.1": ("libx","libxdamage"),
 "libxfixes.so.3": ("libx","libxfixes"), "libxrandr.so.2": ("libx","libxrandr"),
 "libcups.so.2": ("c","cups"), "libasound.so.2": ("a","alsa-lib"),
 "libnss3.so": ("n","nss"), "libnspr4.so": ("n","nspr"),
}
sub, pkg = guesses.get(lib, (None, None))
if not sub:
    # case-insensitive fallback: libXdamage.so.1 -> libxdamage
    lowered = lib.lower()
    for key, value in guesses.items():
        if key.lower() == lowered:
            sub, pkg = value
            break
if not sub and lib.lower().startswith("libx"):
    sub, pkg = "libx", lib.lower().split(".so")[0]
if not sub:
    print("unknown mapping for", lib); sys.exit(1)
url = f"{BASE}/{sub}/{pkg}/"
html = urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30).read().decode("utf8","ignore")
files = [f for f in re.findall(r'href="([^"]+_amd64\.deb)"', html) if 'dev' not in f and 'dbg' not in f]
if not files:
    print("no candidate for", pkg); sys.exit(1)
# Guessing a package name from a soname is unreliable: the pool directory for libatk-1.0.so.0
# yields gir1.2-atk-1.0 and libatk1.0-0, and "sorted last" or "prefix match" each picked the
# wrong one in turn (libxkbregistry0, libnss3-tools -- neither contains the missing soname).
# So stop guessing and verify: try candidates in ranked order, extract each, and accept the first
# one that actually puts the missing soname on disk. Self-correcting, no mapping table to maintain.
base = lib.split(".so")[0]
norm = lambda text: re.sub(r"[^a-z0-9]", "", text.lower())

def rank(name):
    stem = name.split('_')[0]
    stem_norm = norm(stem)
    if stem_norm == norm(base):
        return (0, name)
    if stem_norm.startswith(norm(base)):
        return (1, name)
    if norm(base).startswith(stem_norm):
        return (2, name)
    return (3, name)

def soname_present():
    for dirpath, _dirnames, filenames in os.walk(root):
        if lib in filenames:
            return True
    return False

for pick in sorted(files, key=rank):
    print("trying", pick)
    dest = str(BROWSER / "debs" / pick)
    os.makedirs(str(BROWSER / "debs"), exist_ok=True)
    if not os.path.exists(dest):
        open(dest, 'wb').write(urllib.request.urlopen(urllib.request.Request(url + pick, headers=UA), timeout=90).read())
    work = str(BROWSER / "work" / pick)
    os.makedirs(work, exist_ok=True)
    subprocess.run(["ar", "x", dest], cwd=work, check=True)
    extracted = False
    for member in ("data.tar.xz", "data.tar.gz"):
        path = os.path.join(work, member)
        if os.path.exists(path):
            with tarfile.open(path) as tf:
                tf.extractall(root, filter="data")
            extracted = True
            break
    if not extracted:
        continue
    if soname_present():
        print("installed", pick)
        sys.exit(0)
    print("  -> did not contain", lib)

print("no candidate provided", lib)
sys.exit(1)
