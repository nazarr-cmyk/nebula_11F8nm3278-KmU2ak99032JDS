"""Локальный Steam: работает в фоне, без главного окна."""
import os, re, shutil, subprocess, time
from pathlib import Path

def reg(name, sub=""):
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam" + sub) as k:
            return winreg.QueryValueEx(k, name)[0]
    except (ImportError, OSError):
        return None

def root():
    p = reg("SteamPath")
    if not p or not (Path(p) / "steam.exe").exists():
        raise RuntimeError("Steam не найден. Установи его и один раз войди в аккаунт.")
    return Path(p)

def field(text, key):
    m = re.search(rf'"{key}"\s+"((?:\\.|[^"\\])*)"', text, re.I)
    return m[1].replace("\\\\", "\\") if m else ""

def libraries():
    main = root()
    vdf = main / "steamapps" / "libraryfolders.vdf"
    text = vdf.read_text("utf-8", "ignore") if vdf.exists() else ""
    paths = [main] + [Path(p.replace("\\\\", "\\")) for p in re.findall(r'"path"\s+"([^"]+)"', text)]
    return list({os.path.normcase(str(p)): p / "steamapps" for p in paths if (p / "steamapps").is_dir()}.values())

def games():
    out = {}
    for lib in libraries():
        for f in lib.glob("appmanifest_*.acf"):
            t = f.read_text("utf-8", "ignore")
            num = lambda k: int(field(t, k) or 0)
            out[str(num("appid"))] = dict(name=field(t, "name"), installed=bool(num("StateFlags") & 4),
                update=bool(num("StateFlags") & 2), done=num("BytesDownloaded"), total=num("BytesToDownload"),
                size=num("SizeOnDisk"), file=str(f), dir=field(t, "installdir"))
    return out

def steam(*args):
    subprocess.Popen([str(root() / "steam.exe"), *args], cwd=str(root()))

def stop():
    if reg("RunningAppID"):
        raise RuntimeError("Сначала закрой запущенную игру.")
    if not reg("pid", r"\ActiveProcess"):
        return
    steam("-shutdown")
    for _ in range(60):
        time.sleep(0.5)
        if not reg("pid", r"\ActiveProcess"):
            return
    raise RuntimeError("Steam не закрылся. Закрой его в трее и повтори.")

def play(a):
    steam("-silent", "-applaunch", a)

def install(a, name):
    if a in games():
        return steam("-silent")
    stop()
    folder = re.sub(r'[<>:"/\\|?*]', "", name).strip(" .") or f"app_{a}"
    fields = {"appid": a, "Universe": "1", "name": folder, "StateFlags": "1026", "installdir": folder}
    body = "".join(f'\t"{k}"\t\t"{v}"\n' for k, v in fields.items())
    (libraries()[0] / f"appmanifest_{a}.acf").write_text('"AppState"\n{\n' + body + "}\n", "utf-8")
    steam("-silent")

def uninstall(a):
    g = games().get(a)
    if not g:
        raise RuntimeError("Игра не установлена.")
    manifest = Path(g["file"])
    common = manifest.parent / "common"
    folder = common / g["dir"]
    # удаляем только папку прямо внутри steamapps/common
    if g["dir"] in ("", ".", "..") or Path(g["dir"]).name != g["dir"] or folder.is_symlink():
        raise RuntimeError("Подозрительный путь к игре, ничего не удалено.")
    stop()
    if folder.exists():
        shutil.rmtree(folder)
    manifest.unlink()
    steam("-silent")
