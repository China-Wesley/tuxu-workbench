import base64
import binascii
import re
import shutil
from common import *

CASES = CONSOLE / "cases"


def payload(raw):
    data = json.loads(raw)
    need(
        isinstance(data, dict)
        and data.get("code") == 0
        and isinstance(data.get("data"), dict),
        "解析响应需要 code=0 和 data",
    )
    d = data["data"]
    urls = d.get("sourceImageUrls")
    need(
        isinstance(urls, list)
        and 1 <= len(urls) <= 30
        and all(isinstance(u, str) and u for u in urls),
        "参考原图列表有误",
    )
    return d


def image_bytes(uri):
    match = re.fullmatch(r"data:image/(png|jpeg);base64,([A-Za-z0-9+/=]+)", uri or "")
    need(match, "需要 PNG/JPEG 的完整 data URI")
    try:
        raw = base64.b64decode(match[2], validate=True)
    except binascii.Error as e:
        raise Problem("无效 Base64") from e
    ext = "png" if match[1] == "png" else "jpg"
    need(
        raw.startswith(b"\x89PNG\r\n\x1a\n" if ext == "png" else b"\xff\xd8\xff"),
        "图像类型不匹配",
    )
    return ext, raw


def info(folder):
    raw = (folder / "reference.json").read_bytes()
    d = payload(raw)
    return dict(
        id=folder.name,
        title=d.get("sourceTitle") or folder.name,
        pages=len(d["sourceImageUrls"]),
        comments=len(d.get("comments") or []),
        sha256=sha(raw),
        preview=f"/api/cases/{folder.name}/references/1",
    )


def folder_for(case, runs=None):
    key = ident(case)
    if runs and re.fullmatch(r"tx-[0-9a-f]{32}", key):
        imported = runs / ".studio/cases" / key
        if imported.is_dir():
            return imported
    return CASES / key


def cases(runs=None):
    roots = [CASES] + ([runs / ".studio/cases"] if runs else [])
    folders = {
        p.parent.name: p.parent for root in roots for p in root.glob("*/reference.json")
    }
    return [info(folders[k]) for k in sorted(folders)]


def files(folder):
    data = payload((folder / "reference.json").read_bytes())
    lookup = read(folder / "image-previews.json", {})
    urls = data["sourceImageUrls"]
    need(set(lookup) == set(urls), "原图索引与参考 URL 不匹配")
    return [image_bytes(lookup[url]) for url in urls]


def freeze(case, dest, runs=None):
    folder = folder_for(case, runs)
    need((folder / "reference.json").is_file(), "用例不存在", 404)
    dest.mkdir(parents=True)
    raw = (folder / "reference.json").read_bytes()
    atomic(dest / "reference.json", raw)
    for n, (ext, data) in enumerate(files(folder), 1):
        atomic(dest / f"ref-{n:02}.{ext}", data)
    return sha(raw)
