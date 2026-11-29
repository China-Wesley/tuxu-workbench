"""Bind a child turn's native ImageGen completion to its input bytes and new PNG."""
import base64
import binascii
import hashlib
import os
import re
import stat
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

from store import Problem, media, require


MAX_IMAGE_BYTES = 32 * 1024**2


@dataclass(frozen=True)
class ImageSnapshot:
    child: str
    directory: Path
    existing: frozenset
    inputs: tuple


def begin_card_image(image_root, child, attachments):
    try:
        child = str(UUID(child))
    except (ValueError, TypeError, AttributeError) as err:
        raise Problem("生图需要有效的子 Agent 线程回执", 422) from err
    directory = Path(image_root).resolve() / child
    require(not directory.is_symlink(), "子 Agent 图片目录无效", 502)
    require(not directory.exists() or directory.is_dir(), "子 Agent 图片目录无效", 502)
    existing = frozenset(p.name for p in directory.iterdir()) if directory.exists() else frozenset()
    inputs = []
    for value in attachments:
        try:
            path = Path(value).resolve(strict=True)
            require(path.is_file(), "生图参考附件不是可读取的文件", 422)
            with path.open("rb") as src:
                digest = hashlib.sha256()
                for chunk in iter(lambda:src.read(256*1024), b""):
                    digest.update(chunk)
        except OSError as err:
            raise Problem("无法读取本卡的生图参考附件", 422) from err
        inputs.append((str(path), digest.hexdigest()))
    require(inputs, "生成配图前需要领取原图和参考附件", 422)
    return ImageSnapshot(child, directory, existing, tuple(inputs))


def _path_hash(row):
    require(isinstance(row, dict) and isinstance(row.get("path"), str)
            and Path(row["path"]).is_absolute() and isinstance(row.get("sha256"), str),
            "参考附件缺少原生路径或 SHA-256 回执", 502)
    return str(Path(row["path"]).resolve()), row["sha256"]


def _input_evidence(snap, item, turn):
    rows = item.get("inputImages", [])
    require(isinstance(rows, list) and all(isinstance(row, dict) for row in rows),
            "ImageGen 的参考附件回执无效", 502)
    if rows and all("path" in row for row in rows):
        require(sorted(map(_path_hash, rows)) == sorted(snap.inputs),
                "ImageGen 实际读取的参考附件或 SHA-256 与本轮不符", 502)
        return "imageGeneration.inputImages"
    # Older hosts return image indices (or omit inputImages). The transport must
    # provide the manifest of bytes it actually delivered to this child turn.
    delivered = turn.get("deliveredImages")
    require(isinstance(delivered, list) and tuple(map(_path_hash, delivered)) == snap.inputs,
            "本轮缺少对应子 Agent 已领取原图和参考附件的字节回执", 502)
    if rows:
        indices = [row.get("imageIndex") for row in rows]
        require(all(type(i) is int and "path" not in row for i, row in zip(indices, rows)),
                "ImageGen 的附件索引不完整", 502)
        count = len(snap.inputs)
        first = min(indices)
        require(first in (0, 1) and sorted(indices) == list(range(first, first+count)),
                "ImageGen 实际使用的附件索引与本轮不符", 502)
        for i, row in zip(indices, rows):
            require("sha256" not in row or row["sha256"] == snap.inputs[i-first][1],
                    "ImageGen 的附件索引与 SHA-256 不符", 502)
    return "childTurn.deliveredImages"


def _inline_digest(item):
    data = item.get("result")
    if not data:
        return None
    require(isinstance(data, str), "ImageGen 返回的内嵌图片无效", 502)
    data = data.removeprefix("data:image/png;base64,")
    require(len(data) <= (MAX_IMAGE_BYTES+2)//3*4, "ImageGen 内嵌图片超过大小限制", 502)
    try:
        raw = base64.b64decode(data, validate=True)
    except (ValueError, binascii.Error) as err:
        raise Problem("ImageGen 返回的内嵌图片无法解码", 502) from err
    return hashlib.sha256(raw).hexdigest()


def _generated_png(snap, saved_path):
    directory = snap.directory
    try:
        fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            if saved_path is not None:
                require(isinstance(saved_path, str) and Path(saved_path).is_absolute()
                        and Path(saved_path).parent.resolve() == directory,
                        "ImageGen 保存路径不属于本卡的子 Agent", 502)
                name = Path(saved_path).name
            else:
                # There is one writer per child. With no savedPath we require a
                # single new file after the verified native turn's generation.
                new = [n for n in os.listdir(fd) if n.lower().endswith(".png") and n not in snap.existing]
                require(len(new) == 1, "本轮缺少唯一的新 ImageGen PNG 回执", 502)
                name = new[0]
            require(name.lower().endswith(".png") and name not in snap.existing,
                    "ImageGen 回执没有指向本轮新增的 PNG", 502)
            raw_fd = os.open(name, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=fd)
            with os.fdopen(raw_fd, "rb") as src:
                info = os.fstat(src.fileno())
                require(stat.S_ISREG(info.st_mode) and 0 < info.st_size <= MAX_IMAGE_BYTES,
                        "ImageGen 输出文件无效或超过大小限制", 502)
                data = src.read(MAX_IMAGE_BYTES+1)
            require(len(data) == info.st_size and data.startswith(b"\x89PNG\r\n\x1a\n"),
                    "ImageGen 输出不是完整的 PNG 文件", 502)
            return name, data
        finally:
            os.close(fd)
    except OSError as err:
        raise Problem("无法读取本轮子 Agent 生成的 PNG 文件", 502) from err


def collect_card_image(snap, turn, task):
    require(turn.get("threadId") == snap.child and turn.get("id") and turn.get("status") == "completed",
            "缺少本卡子 Agent 已完成的原生生图回合", 502)
    items = turn.get("items")
    require(isinstance(items, list) and all(isinstance(i, dict) for i in items), "缺少本轮工具事件", 502)
    native = [i for i in items if i.get("type") == "imageGeneration"]
    completed = [i for i in native if i.get("status") == "completed" and i.get("failure") is None]
    selection=None
    if len(completed)>1:
        # The child can inspect a first render and refine it. Only its final,
        # public answer can select a variant, by its exact native output path.
        answer=turn.get("finalAnswer") or ""
        require(isinstance(answer,str),"子 Agent 的终答没有指定唯一的原生 PNG",502)
        chosen=[]
        for variant in completed:
            path=variant.get("savedPath")
            if isinstance(path,str) and Path(path).parent==snap.directory and re.search(
                    r"(?<![\w./%-])"+re.escape(path)+r"(?![\w./%-])",answer):
                chosen.append(variant)
        require(len(chosen)==1,"本轮有多个成功的 ImageGen 结果，子 Agent 终答未指定唯一原生 PNG",502)
        item=chosen[0]
        selection="finalAnswer.savedPath"
    else:
        require(completed and completed[0] is native[-1],"缺少本轮唯一成功的原生 ImageGen 工具回执",502)
        item=completed[0]
    require(item.get("id"),"缺少原生 ImageGen 工具标识",502)
    source = _input_evidence(snap, item, turn)
    filename, data = _generated_png(snap, item.get("savedPath"))
    digest = hashlib.sha256(data).hexdigest()
    for expected in (_inline_digest(item), item.get("sha256")):
        require(expected is None or expected == digest, "ImageGen 工具回执与保存 PNG 的 SHA-256 不符", 502)
    receipt=dict(threadId=snap.child, task=task, turnId=turn["id"], itemId=item["id"],
                image=media(data), filename=filename, sha256=digest,
                inputEvidence=source, inputImages=[dict(path=path, sha256=sha) for path, sha in snap.inputs])
    if selection:receipt.update(selectionEvidence=selection,generationCount=len(completed))
    return receipt
