"""Установщик Nebula: берёт последнюю версию из GitHub. Ключи: --update, --uninstall."""
import os, shutil, subprocess, sys, tempfile, threading, time, traceback, zipfile
from pathlib import Path
import webview
import updater

APP = Path(os.getenv("LOCALAPPDATA") or Path.home()) / "Programs" / "Nebula"
KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\Nebula"
HIDE = getattr(subprocess, "CREATE_NO_WINDOW", 0)
MODE = "uninstall" if "--uninstall" in sys.argv else "update" if "--update" in sys.argv else "install"

def log():
    with open(Path(tempfile.gettempdir()) / "NebulaSetup.log", "a", encoding="utf-8") as f:
        traceback.print_exc(file=f)

def shortcuts(desktop=True, remove=False):
    exe = str(APP / "Nebula.exe").replace("'", "''")
    ps = "$w=New-Object -ComObject WScript.Shell;"
    for place in ("Programs", "Desktop"):
        path = f"(Join-Path ([Environment]::GetFolderPath('{place}')) 'Nebula.lnk')"
        if remove:
            ps += f"Remove-Item {path} -ErrorAction SilentlyContinue;"
        elif place == "Programs" or desktop:
            ps += f"$s=$w.CreateShortcut({path});$s.TargetPath='{exe}';$s.Save();"
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], creationflags=HIDE, check=True)

def register(version):
    import winreg
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, KEY) as k:
        for name, value in {"DisplayName": "Nebula", "DisplayVersion": version,
                            "DisplayIcon": str(APP / "Nebula.exe"),
                            "UninstallString": f'"{APP / "NebulaSetup.exe"}" --uninstall'}.items():
            winreg.SetValueEx(k, name, 0, winreg.REG_SZ, value)

def move(src, dst):
    for attempt in range(60):  # антивирус или закрывающаяся программа могут держать папку
        try:
            return src.rename(dst)
        except OSError as e:
            if attempt == 59:
                raise RuntimeError(f"Не могу заменить файлы ({e.strerror}). Перезагрузи компьютер и повтори.")
            time.sleep(0.5)

class Api:
    def __init__(self):
        self.s = dict(mode=MODE, pct=0, text="", done=False, error="", busy=False)

    def state(self):
        return self.s

    def start(self, desktop=True):
        if not self.s["busy"]:
            self.s.update(busy=True, error="", pct=0)
            threading.Thread(target=self.work, args=(desktop,), daemon=True).start()

    def work(self, desktop):
        try:
            (self.remove if MODE == "uninstall" else self.install)(desktop)
            self.s.update(done=True, pct=100)
        except Exception as e:
            log()
            self.s["error"] = f"Ошибка: {e}"
        self.s["busy"] = False

    def install(self, desktop):
        self.s["text"] = "Ищу последнюю версию"
        version, assets = updater.latest()
        APP.parent.mkdir(parents=True, exist_ok=True)
        new, old = APP.with_name("Nebula.new"), APP.with_name(f"Nebula.old-{int(time.time())}")
        with tempfile.TemporaryDirectory() as tmp:
            pack = Path(tmp) / "Nebula.zip"
            self.s["text"] = "Скачиваю Nebula"
            updater.download(assets["Nebula.zip"], pack, lambda p: self.s.update(pct=p * 0.9))
            self.s["text"] = "Устанавливаю"
            shutil.rmtree(new, ignore_errors=True)
            zipfile.ZipFile(pack).extractall(new)
        if getattr(sys, "frozen", False):
            shutil.copy(sys.executable, new / "NebulaSetup.exe")
        if os.name == "nt":  # закрываем Nebula, иначе Windows не даст заменить файлы
            time.sleep(2)
            subprocess.run(["taskkill", "/F", "/IM", "Nebula.exe"], creationflags=HIDE, capture_output=True)
        if APP.exists():
            move(APP, old)
        try:
            move(new, APP)
        except Exception:
            if old.exists():
                old.rename(APP)
            raise
        shutil.rmtree(old, ignore_errors=True)
        if MODE == "install":
            try:
                shortcuts(desktop)
            except Exception:
                log()  # без ярлыка программа всё равно установлена
        register(version)
        self.s["text"] = "Nebula установлена"

    def remove(self, _):
        import winreg
        try:
            open(APP / "Nebula.exe", "ab").close()
        except PermissionError:
            raise RuntimeError("Сначала закрой Nebula.")
        except FileNotFoundError:
            pass
        shortcuts(remove=True)
        try:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, KEY)
        except FileNotFoundError:
            pass
        self.s["text"] = "Nebula удалена"

    def finish(self):
        if MODE == "uninstall" and self.s["done"]:
            subprocess.Popen(f'cmd /c ping -n 5 127.0.0.1 >nul & rmdir /s /q "{APP}"',
                             creationflags=HIDE, cwd=tempfile.gettempdir())
        elif self.s["done"]:
            subprocess.Popen([str(APP / "Nebula.exe")], cwd=str(APP))
        webview.windows[0].destroy()

PAGE = """<!doctype html><meta charset="utf-8">
<link href="https://fonts.googleapis.com/css2?family=Manrope:wght@400;600;800&display=swap" rel="stylesheet">
<style>
body{margin:0;height:100vh;overflow:hidden;display:grid;grid-template-columns:230px 1fr;color:#eceef1;font:14px Manrope,system-ui,sans-serif;background:radial-gradient(90% 90% at 0 40%,#26346a,#0c0d0f 70%)}
svg{width:190px;margin:auto}.moon{transform-origin:100px 100px}.busy .moon{animation:spin 2.4s linear infinite}@keyframes spin{to{transform:rotate(360deg)}}
@media(prefers-reduced-motion:reduce){.busy .moon{animation:none}}
main{padding:56px 36px 32px;display:flex;flex-direction:column;align-items:flex-start}h1{font-size:40px;margin:0 0 8px}p{color:#9aa1ad;line-height:1.6;margin:0 0 20px}
button{font:inherit;font-weight:800;color:#fff;border:0;border-radius:8px;padding:12px 32px;cursor:pointer;background:linear-gradient(110deg,#6f8cff,#a77bff)}button:focus-visible{outline:2px solid #9fc4ff;outline-offset:2px}
.meter{width:100%;height:6px;border-radius:3px;background:#ffffff14;margin-bottom:12px}.meter i{display:block;height:100%;width:0;border-radius:3px;background:linear-gradient(90deg,#6f8cff,#a77bff);transition:width .3s}
footer{margin-top:auto}[hidden]{display:none!important}
</style>
<svg viewBox="0 0 200 200"><defs><linearGradient id="g" x2="1" y2="1"><stop stop-color="#6f8cff"/><stop offset="1" stop-color="#b57bff"/></linearGradient></defs>
<circle cx="100" cy="100" r="36" fill="url(#g)"/><circle cx="100" cy="100" r="78" fill="none" stroke="#ffffff22"/><g class="moon"><circle cx="178" cy="100" r="8" fill="#fff"/></g></svg>
<main><h1>Nebula</h1><p id="text"></p><div class="meter" hidden><i></i></div><label><input type="checkbox" id="desk" checked> Ярлык на рабочем столе</label><footer><button id="go"></button></footer></main>
<script>
const $=id=>document.getElementById(id),meter=document.querySelector('.meter');
addEventListener('pywebviewready',async()=>{const api=pywebview.api;
 async function tick(){const s=await api.state(),un=s.mode==='uninstall';
  document.body.classList.toggle('busy',s.busy);meter.hidden=!s.busy;meter.firstChild.style.width=s.pct+'%';
  $('desk').parentElement.hidden=s.mode!=='install'||s.busy||s.done;
  $('text').textContent=s.error||s.text||(un?'Удалить Nebula с этого компьютера? Игры и настройки останутся.':'Твоя библиотека игр в одном месте. Скачаю последнюю версию из GitHub.');
  $('go').hidden=s.busy;$('go').textContent=s.done?(un?'Закрыть':'Запустить'):s.error?'Повторить':un?'Удалить':'Установить';
  $('go').onclick=()=>s.done?api.finish():api.start($('desk').checked);
  setTimeout(tick,250)}
 if((await api.state()).mode==='update')await api.start(false);tick()});
</script>"""

if __name__ == "__main__":
    os.chdir(tempfile.gettempdir())  # не держим папку программы
    os.environ["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    webview.create_window("Установка Nebula", html=PAGE, js_api=Api(), width=680, height=440, resizable=False, background_color="#0c0d0f")
    webview.start()
