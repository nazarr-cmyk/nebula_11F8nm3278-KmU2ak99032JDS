"""Локальный Steam: работает в фоне, без главного окна."""
import os, re, shutil, subprocess, threading, time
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
                size=num("SizeOnDisk"), file=str(f), dir=field(t, "installdir"),
                build=field(t, "buildid"), updated=num("LastUpdated"), path=str(lib / "common" / field(t, "installdir")),
                free=shutil.disk_usage(lib).free)
    out.pop("228980", None)  # общие компоненты Steam: удалять нельзя, они нужны играм
    return out

def activity():
    """Хвост журнала загрузок Steam: что происходит прямо сейчас."""
    log = root() / "logs" / "content_log.txt"
    if not log.exists():
        return {"lines": [], "rate": ""}
    with open(log, "rb") as f:
        f.seek(max(0, log.stat().st_size - 40000))
        lines = f.read().decode("utf-8", "ignore").splitlines()[-200:]
    rates = re.findall(r"Current download rate: ([\d.]+) Mbps", "\n".join(lines))
    return {"lines": lines, "rate": rates[-1] if rates else ""}

def close_main_window(until):
    """Убирает главное окно Steam в трей. Вход, лицензии и обновление не трогает."""
    import ctypes
    from ctypes import wintypes as wt
    user, kernel = ctypes.windll.user32, ctypes.windll.kernel32

    def owner(hwnd):
        pid, size = wt.DWORD(), wt.DWORD(520)
        user.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        handle = kernel.OpenProcess(0x1000, False, pid.value)
        if not handle:
            return ""
        buf = ctypes.create_unicode_buffer(520)
        kernel.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size))
        kernel.CloseHandle(handle)
        return os.path.basename(buf.value).lower()

    @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def check(hwnd, _):
        title = ctypes.create_unicode_buffer(64)
        user.GetWindowTextW(hwnd, title, 64)
        if title.value == "Steam" and user.IsWindowVisible(hwnd) and owner(hwnd) == "steamwebhelper.exe":
            user.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE: Steam остаётся в трее
        return True

    while time.time() < until:
        user.EnumWindows(check, 0)
        time.sleep(0.3)

def steam(*args):
    if os.name == "nt" and "-shutdown" not in args:
        threading.Thread(target=close_main_window, args=(time.time() + 40,), daemon=True).start()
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

def play(a, args=""):
    steam("-silent", "-applaunch", a, *args.split())

def open_folder(a):
    g = games().get(a)
    if not g or not os.path.isdir(g["path"]):
        raise RuntimeError("Папка игры не найдена.")
    os.startfile(g["path"])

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
