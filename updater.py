"""Последний релиз на GitHub: узнать версию и скачать файл с проверкой."""
import hashlib, json, urllib.error, urllib.request as rq

REPO = "nazarr-cmyk/nebula_11F8nm3278-KmU2ak99032JDS"

def latest():
    req = rq.Request(f"https://api.github.com/repos/{REPO}/releases/latest", headers={"User-Agent": "Nebula"})
    try:
        with rq.urlopen(req, timeout=15) as r:
            d = json.load(r)
    except urllib.error.HTTPError as e:
        raise RuntimeError("Релиз не найден. Репозиторий должен быть публичным, а сборка завершённой."
                           if e.code == 404 else f"GitHub ответил ошибкой {e.code}. Попробуй позже.")
    return d["tag_name"], {a["name"]: a for a in d["assets"]}

def download(asset, path, progress=lambda p: None):
    h, done = hashlib.sha256(), 0
    with rq.urlopen(asset["browser_download_url"], timeout=30) as r, open(path, "wb") as f:
        while chunk := r.read(1 << 16):
            f.write(chunk)
            h.update(chunk)
            done += len(chunk)
            progress(min(100, done * 100 // max(asset["size"], 1)))
    if asset.get("digest") != "sha256:" + h.hexdigest():
        raise RuntimeError("Файл скачался повреждённым. Попробуй ещё раз.")
