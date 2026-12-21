"""Validation, immutable review snapshots and the text handoff shared with connected agents."""

import base64
import binascii
import io
import json
import sqlite3
import time
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit

from fastapi import HTTPException
from PIL import Image, ImageOps, UnidentifiedImageError
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

ROOT = Path(__file__).resolve().parent
Short = Annotated[str, StringConstraints(min_length=1, max_length=120)]
Text = Annotated[str, StringConstraints(max_length=6000)]
Slug = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9-]{0,62}$")]
Coord = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]
Revision = Annotated[str, StringConstraints(pattern=r"^([a-f0-9]{40}|[a-f0-9]{64})$")]
Status = Literal["approved", "changes", "rejected", "pending"]
NAMES = {
    "pending": "Needs review",
    "approved": "Approved",
    "changes": "Changes requested",
    "rejected": "Rejected",
    "released": "Released",
    "archive": "Archive",
}


def now():
    return int(time.time())


def digest(value):
    from hashlib import sha256

    return sha256(value.encode()).hexdigest()


def check_url(value):
    if not value:
        return value
    if any(c.isspace() or ord(c) < 32 or c == "\\" for c in value):
        raise ValueError("Invalid test link.")
    url = urlsplit(value)
    if not (
        url.scheme == "https"
        and url.hostname
        and not url.username
        and not url.password
        and (url.port is None or url.port > 0)
    ):
        raise ValueError("Enter a full HTTPS test URL.")
    return value


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Project(Input):
    slug: Slug
    name: Short
    repo: str = Field(default="", pattern=r"^$|^[0-9A-Za-z_-]{1,100}/[0-9A-Za-z_.-]{1,100}$")
    target: str = Field(default="", max_length=1600)

    @model_validator(mode="after")
    def valid(self):
        check_url(self.target)
        if self.repo and self.repo.split("/")[1] in (".", ".."):
            raise ValueError("Invalid GitHub repository.")
        return self


class Shot(Input):
    label: Short
    data: str = Field(min_length=1, max_length=12_000_000)
    prior: bool = False

    def decode(self):
        try:
            raw = base64.b64decode(self.data, validate=True)
            with Image.open(io.BytesIO(raw), formats=["PNG", "JPEG", "WEBP"]) as im:
                if (
                    im.width * im.height > 18_000_000
                    or max(im.size) > 20000
                    or getattr(im, "is_animated", False)
                ):
                    raise HTTPException(422, "Use a still screenshot of at most 18 megapixels.")
                clean = ImageOps.exif_transpose(im).convert(
                    "RGBA" if im.has_transparency_data else "RGB"
                )
                clean.info.clear()
                out = io.BytesIO()
                clean.save(out, "PNG", compress_level=3)
                return clean.width, clean.height, out.getvalue()
        except (
            binascii.Error,
            UnidentifiedImageError,
            Image.DecompressionBombError,
            OSError,
            ValueError,
        ):
            raise HTTPException(422, "Upload a valid PNG, JPEG or WebP screenshot.") from None


class Feature(Input):
    title: Short
    summary: Text = ""
    target: str = Field(default="", max_length=1600)
    images: list[Shot] = Field(default_factory=list, max_length=24)

    @model_validator(mode="after")
    def pairs(self):
        check_url(self.target)
        current = {s.label for s in self.images if not s.prior}
        previous = {s.label for s in self.images if s.prior}
        if not previous <= current or len(current) + len(previous) != len(self.images):
            raise ValueError("Use unique labels and match each before image to an after image.")
        return self


class Build(Input):
    project: Slug
    version: Short
    title: Short
    revision: Revision
    notes: str = Field(default="", max_length=40000)
    features: list[Feature] = Field(min_length=1, max_length=40)


class Mark(Input):
    kind: Literal["pin", "circle", "rectangle", "arrow", "highlight"]
    x: Coord
    y: Coord
    endX: Coord
    endY: Coord


class Comment(Input):
    image: int | None = None
    mark: Mark | None = None
    message: str = Field(min_length=1, max_length=6000)


class CommentEdit(Input):
    message: str = Field(min_length=1, max_length=6000)
    version: int = Field(ge=0, strict=True)


class Decision(Input):
    status: Status
    message: Text = ""
    revision: Revision


class Resolve(Input):
    resolved: bool


class Release(Input):
    revision: Revision


def connect(path):
    # FastAPI can run dependency teardown on a different worker. Each request owns its connection.
    db = sqlite3.connect(path, timeout=15, check_same_thread=False)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    return db


def one(db, sql, *params):
    row = db.execute(sql, params).fetchone()
    if row is None:
        raise HTTPException(404, "That review item could not be found.")
    return dict(row)


def rows(db, sql, *params):
    return [dict(r) for r in db.execute(sql, params)]


def insert_build(db, item, *, archive=False, created=None):
    project = one(db, "SELECT target FROM projects WHERE slug=?", item.project)
    if db.execute(
        "SELECT 1 FROM builds WHERE project=? AND revision=?", (item.project, item.revision)
    ).fetchone():
        raise HTTPException(
            409, "This revision already has a review. Use its existing link or submit a new revision."
        )
    # Validate the complete set before taking a write lock.
    images = []
    size = 0
    for feature in item.features:
        if not feature.images and not feature.target and not project["target"] and not feature.summary:
            raise HTTPException(422, "Add a description, test link or screenshot for every feature.")
        for image in feature.images:
            decoded = image.decode()
            size += len(decoded[2])
            if size > 70_000_000:
                raise HTTPException(413, "Use smaller screenshots for this review.")
            images.append(decoded)
    b = db.execute(
        """INSERT INTO builds(project,version,title,revision,notes,created,archived)
                    VALUES (?,?,?,?,?,?,?)""",
        (item.project, item.version, item.title, item.revision, item.notes, created or now(), archive),
    ).lastrowid
    for feature in item.features:
        f = db.execute(
            "INSERT INTO features(build,title,summary,target) VALUES (?,?,?,?)",
            (b, feature.title, feature.summary, feature.target or project["target"]),
        ).lastrowid
        for shot in feature.images:
            db.execute(
                "INSERT INTO images(feature,label,prior,width,height,content) VALUES (?,?,?,?,?,?)",
                (f, shot.label, shot.prior, *images.pop(0)),
            )
    return b


def build_status(features):
    states = {f["status"] for f in features}
    return next(s for s in ("rejected", "changes", "pending", "approved") if s in states)


def build_info(db, bid):
    b = one(db, "SELECT * FROM builds WHERE id=?", bid)
    features = rows(db, "SELECT * FROM features WHERE build=? ORDER BY id", bid)
    for f in features:
        f["images"] = rows(
            db, "SELECT id,label,prior,width,height FROM images WHERE feature=? ORDER BY id", f["id"]
        )
        f["comments"] = rows(
            db,
            """SELECT c.*, (SELECT count(*) FROM comment_edits WHERE comment=c.id) AS version
               FROM comments c WHERE feature=? ORDER BY c.id""",
            f["id"],
        )
        for c in f["comments"]:
            c["mark"] = json.loads(c["mark"]) if c["mark"] else None
        f["decisions"] = rows(db, "SELECT * FROM decisions WHERE feature=? ORDER BY id DESC", f["id"])
        f["status"] = f["decisions"][0]["status"] if f["decisions"] else "pending"
    b["features"] = features
    b["status"] = "archive" if b["archived"] else "released" if b["released"] else build_status(features)
    return b


def summaries(db, project, *, reviewer=False):
    # Receipt and merge state are for the reviewer. Agents only see their own receipts.
    state = "b.submitted,b.merged," if reviewer else ""
    q = f"""SELECT b.id,b.revision,b.title,b.version,b.project,b.created,b.released,b.archived,{state}f.id feature,
            (SELECT status FROM decisions WHERE feature=f.id ORDER BY id DESC LIMIT 1) status,
            (SELECT count(*) FROM comments WHERE feature=f.id AND resolved IS NULL) open
            FROM reviewer_builds b JOIN features f ON f.build=b.id WHERE b.project=? ORDER BY b.id DESC,f.id"""
    builds = {}
    for item in rows(db, q, project):
        status, opened = item.pop("status") or "pending", item.pop("open")
        item.pop("feature")
        b = builds.setdefault(item["id"], dict(**item, states=[], open=0))
        b["open"] += opened
        b["states"].append({"status": status})
    for b in builds.values():
        states = b.pop("states")
        b["total"] = len(states)
        b["approved"] = sum(f["status"] == "approved" for f in states)
        if reviewer:
            b["merged"] = bool(b["merged"])
            b["undecided"] = sum(f["status"] == "pending" for f in states)
        b["status"] = (
            "archive" if b["archived"] else "released" if b["released"] else build_status(states)
        )
    return list(builds.values())


def report(b, origin):
    link = f"{origin}/review/?build={b['id']}"
    lines = [
        f"# {b['project']} · {b['version']} · {b['title']}",
        f"Revision {b['revision']}",
        NAMES[b["status"]],
        link,
        "",
    ]
    for f in b["features"]:
        lines += [f"## {f['title']} — {NAMES[f['status']]}", f"{link}&feature={f['id']}"]
        if f["target"]:
            lines.append("Test " + f["target"])
        if f["summary"]:
            lines.append(f["summary"])
        if f["decisions"] and f["decisions"][0]["message"]:
            lines.append("Decision note — " + f["decisions"][0]["message"])
        images = {i["id"]: i["label"] for i in f["images"]}
        for n, c in enumerate(f["comments"], 1):
            mark = c["mark"]
            where = images.get(c["image"], "Feature")
            if mark:
                where += " · {} ({:.1%}, {:.1%})".format(mark["kind"], mark["x"], mark["y"])
            lines.append(f"- [{'x' if c['resolved'] else ' '}] {n}. {where} — {c['message']}")
            if mark:
                lines.append(f"  {link}&feature={f['id']}&comment={c['id']}")
        lines.append("")
    return "\n".join(lines)
