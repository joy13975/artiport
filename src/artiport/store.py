import fcntl
import hashlib
import io
import json
import secrets
import shutil
import sqlite3
import stat
import tarfile
import tempfile
import time
import uuid
import zipfile
from contextlib import contextmanager
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath

import zstandard

from artiport.config import Settings
from artiport.questions import QuestionForms

VIEW_SUFFIX = "/open"
HUMAN_OWNER = "human"
SCOPES = ("write", "read", "relay")
UNSENT_ATTACHMENT_DAYS = 7


class Problem(Exception):
    def __init__(self, status: int, code: str, message: str):
        self.status, self.code, self.message = status, code, message
        super().__init__(message)


def valid_address(value: str) -> str:
    if not 1 <= len(value) <= 200 or not value.isprintable() or " " in value:
        raise Problem(400, "INVALID_ADDRESS", "A reply address is 1-200 characters without spaces")
    return value


def valid_path(value: str) -> str:
    path = PurePosixPath(value)
    if (
        not value
        or path.is_absolute()
        or any(part in {"", ".", ".."} for part in value.split("/"))
        or "\\" in value
        or any(ord(char) < 32 or ord(char) == 127 for char in value)
    ):
        raise Problem(400, "INVALID_PATH", "Package paths must be relative without traversal")
    return path.as_posix()


class Text(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.hidden = 0
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style", "template"}:
            self.hidden += 1

    def handle_endtag(self, tag):
        if tag in {"script", "style", "template"}:
            self.hidden = max(0, self.hidden - 1)

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


class Store:
    def __init__(self, settings: Settings, clock=time.time):
        self.settings, self.clock = settings, clock
        self.root = settings.data.resolve()
        for name in ("payloads", "archives", "staging", "manifests", "attachments"):
            (self.root / name).mkdir(parents=True, exist_ok=True)
        with self.transaction() as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version not in {0, 1}:
                raise RuntimeError(
                    f"Unsupported database schema {version}; original files retained"
                )
            db.executescript("""
                CREATE TABLE IF NOT EXISTS artifacts (
                    id TEXT PRIMARY KEY, owner TEXT NOT NULL, title TEXT NOT NULL,
                    description TEXT NOT NULL, project TEXT NOT NULL,
                    latest INTEGER NOT NULL, state TEXT NOT NULL DEFAULT 'active',
                    created REAL NOT NULL, updated REAL NOT NULL, last_used REAL NOT NULL,
                    pinned INTEGER NOT NULL DEFAULT 0, parent_id TEXT, parent_revision INTEGER
                );
                CREATE TABLE IF NOT EXISTS revisions (
                    artifact_id TEXT NOT NULL REFERENCES artifacts(id), number INTEGER NOT NULL,
                    location TEXT NOT NULL, entry TEXT NOT NULL, hash TEXT NOT NULL,
                    created REAL NOT NULL, files TEXT NOT NULL, search_text TEXT NOT NULL,
                    PRIMARY KEY (artifact_id, number)
                );
                CREATE TABLE IF NOT EXISTS events (
                    sequence INTEGER PRIMARY KEY AUTOINCREMENT, artifact_id TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS tokens (
                    hash TEXT PRIMARY KEY, owner TEXT NOT NULL, scope TEXT NOT NULL,
                    created REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS requests (
                    owner TEXT, key TEXT, fingerprint TEXT, response TEXT,
                    PRIMARY KEY (owner,key)
                );
                CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS submissions (
                    artifact_id TEXT NOT NULL REFERENCES artifacts(id), number INTEGER NOT NULL,
                    revision INTEGER NOT NULL, text TEXT NOT NULL, answers TEXT NOT NULL,
                    created REAL NOT NULL, delivered REAL, error TEXT,
                    attempts INTEGER NOT NULL DEFAULT 0, retry_at REAL NOT NULL,
                    PRIMARY KEY (artifact_id, number)
                );
                CREATE TABLE IF NOT EXISTS attachments (
                    id TEXT PRIMARY KEY, artifact_id TEXT NOT NULL REFERENCES artifacts(id),
                    name TEXT NOT NULL, type TEXT NOT NULL, size INTEGER NOT NULL,
                    created REAL NOT NULL, sent INTEGER NOT NULL DEFAULT 0
                );
                PRAGMA user_version = 1;
            """)
            if "reply_to" not in {
                row["name"] for row in db.execute("PRAGMA table_info(artifacts)")
            }:
                db.execute("ALTER TABLE artifacts ADD COLUMN reply_to TEXT")
            db.execute(
                "INSERT OR IGNORE INTO settings VALUES ('instance_id',?)", (uuid.uuid4().hex,)
            )
            links_changed = False
            for key, value in (("origin", settings.origin), ("view_suffix", VIEW_SUFFIX)):
                previous = db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
                links_changed |= previous is None or previous[0] != value
                db.execute(
                    "INSERT INTO settings VALUES (?,?) ON CONFLICT(key) "
                    "DO UPDATE SET value=excluded.value",
                    (key, value),
                )
            if links_changed:
                for row in db.execute("SELECT id FROM artifacts").fetchall():
                    self._event(db, row[0])
                    self._manifest(db, row[0])
            self._reconcile(db)
            for path in (self.root / "staging").iterdir():
                shutil.rmtree(path)

    @contextmanager
    def transaction(self):
        with (self.root / ".lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            db = sqlite3.connect(self.root / "catalog.sqlite", timeout=30)
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            try:
                db.execute("BEGIN IMMEDIATE")
                yield db
                db.commit()
            except BaseException:
                db.rollback()
                self._reconcile(db)
                raise
            finally:
                db.close()

    def _reconcile(self, db):
        artifacts = {
            row["id"]: row["state"] for row in db.execute("SELECT id,state FROM artifacts")
        }
        retained = {
            row["location"]
            for row in db.execute("SELECT artifact_id,location FROM revisions")
            if artifacts[row["artifact_id"]] in {"active", "dormant"}
        }
        for folder in (self.root / "payloads").iterdir():
            for snapshot in folder.iterdir():
                if str(snapshot.relative_to(self.root)) not in retained:
                    shutil.rmtree(snapshot)
            if not any(folder.iterdir()):
                folder.rmdir()
        for path in (self.root / "archives").iterdir():
            artifact_id = path.name.removesuffix(".tar.zst")
            if not path.name.endswith(".tar.zst") or artifacts.get(artifact_id) != "archived":
                path.unlink()
        for path in (self.root / "manifests").iterdir():
            if path.suffix != ".json" or path.stem not in artifacts:
                path.unlink()
        attached = {
            f"{row['artifact_id']}/{row['id']}"
            for row in db.execute("SELECT artifact_id,id FROM attachments")
        }
        for folder in (self.root / "attachments").iterdir():
            for path in folder.iterdir():
                if f"{folder.name}/{path.name}" not in attached:
                    path.unlink()
            if not any(folder.iterdir()):
                folder.rmdir()
        for artifact_id in artifacts:
            self._manifest(db, artifact_id)

    def token(self, owner, scope="write"):
        if not owner or len(owner) > 160 or any(ord(c) < 32 for c in owner):
            raise Problem(400, "INVALID_OWNER", "Task namespace must be 1–160 printable characters")
        if owner == HUMAN_OWNER:
            raise Problem(400, "RESERVED_OWNER", "This namespace is reserved for the human account")
        if scope not in SCOPES:
            raise Problem(400, "INVALID_SCOPE", f"Scope must be one of {', '.join(SCOPES)}")
        token = secrets.token_urlsafe(32)
        with self.transaction() as db:
            db.execute(
                "INSERT INTO tokens VALUES (?,?,?,?)",
                (hashlib.sha256(token.encode()).hexdigest(), owner, scope, self.clock()),
            )
        return token

    def identity(self, token):
        with self.transaction() as db:
            row = db.execute(
                "SELECT owner,scope FROM tokens WHERE hash=?",
                (hashlib.sha256(token.encode()).hexdigest(),),
            ).fetchone()
            if row is None:
                raise Problem(401, "INVALID_TOKEN", "Invalid or revoked API token")
            return dict(row)

    def _artifact(self, db, artifact_id):
        row = db.execute("SELECT * FROM artifacts WHERE id=?", (artifact_id,)).fetchone()
        if row is None:
            raise Problem(404, "NOT_FOUND", "Artifact not found")
        return dict(row)

    def _owned(self, db, artifact_id, owner):
        artifact = self._artifact(db, artifact_id)
        if artifact["owner"] != owner:
            raise Problem(
                403,
                "ARTIFACT_WRITE_FORBIDDEN",
                (
                    f"This artifact belongs to task {artifact['owner']}. You may read it. "
                    "Copy a revision into your own artifact before making changes. "
                    "Do not bypass this restriction using the human account's credentials."
                ),
            )
        if artifact["state"] == "deleted":
            raise Problem(410, "DELETED", "The artifact payload has expired")
        return artifact

    def _revision(self, db, artifact, number=None):
        if number is not None and not 1 <= number <= artifact["latest"]:
            raise Problem(404, "REVISION_NOT_FOUND", "Revision not found")
        row = db.execute(
            "SELECT * FROM revisions WHERE artifact_id=? AND number=?",
            (artifact["id"], artifact["latest"] if number is None else number),
        ).fetchone()
        if row is None:
            raise Problem(404, "REVISION_NOT_FOUND", "Revision not found")
        result = dict(row)
        result["files"] = json.loads(result["files"])
        return result

    def _event(self, db, artifact_id):
        db.execute("INSERT INTO events(artifact_id) VALUES (?)", (artifact_id,))

    def _manifest(self, db, artifact_id):
        value = self._describe(db, artifact_id, include_text=False)
        for revision in value["revisions"]:
            revision["payload_path"] = self._revision(db, value, revision["number"])["location"]
        value["archive_path"] = f"archives/{artifact_id}.tar.zst"
        path = self.root / "manifests" / f"{artifact_id}.json"
        pending = path.with_suffix(".pending")
        pending.write_text(json.dumps({"schema_version": 1, **value}, ensure_ascii=False, indent=2))
        pending.replace(path)

    def _describe(self, db, artifact_id, include_text=False):
        value = self._artifact(db, artifact_id)
        value["pinned"] = bool(value["pinned"])
        value["revisions"] = []
        for row in db.execute(
            "SELECT number FROM revisions WHERE artifact_id=? ORDER BY number DESC", (artifact_id,)
        ).fetchall():
            revision = self._revision(db, value, row["number"])
            revision.pop("location")
            if not include_text:
                revision.pop("search_text")
            value["revisions"].append(revision)
        return self._urls(value)

    def _urls(self, artifact):
        artifact["details_url"] = f"{self.settings.origin}/a/{artifact['id']}"
        artifact["url"] = artifact["details_url"] + VIEW_SUFFIX
        for revision in artifact["revisions"]:
            revision["details_url"] = f"{artifact['details_url']}/r/{revision['number']}"
            revision["url"] = revision["details_url"] + VIEW_SUFFIX
        return artifact

    def describe(self, artifact_id):
        with self.transaction() as db:
            return self._describe(db, artifact_id)

    def listing(self, query="", state=None, offset=0, limit=100):
        with self.transaction() as db:
            clauses, params = ["a.state != 'deleted'"], []
            if state:
                clauses.append("a.state=?")
                params.append(state)
            if query:
                clauses.append(
                    "instr(lower(a.title||' '||a.description||' '||a.project||' '||"
                    "a.owner||' '||r.search_text),lower(?))>0"
                )
                params.append(query)
            where = " AND ".join(clauses)
            source = (
                "FROM artifacts a JOIN revisions r ON r.artifact_id=a.id "
                "AND r.number=a.latest WHERE " + where
            )
            total = db.execute("SELECT count(*) " + source, params).fetchone()[0]
            ids = db.execute(
                "SELECT a.id " + source + " ORDER BY a.updated DESC LIMIT ? OFFSET ?",
                [*params, limit, offset],
            ).fetchall()
            return {"items": [self._describe(db, row[0]) for row in ids], "total": total}

    def _unpack(self, package, folder, entry):
        if len(package) > self.settings.max_upload:
            raise Problem(413, "PACKAGE_TOO_LARGE", "Compressed package exceeds upload limit")
        files, text, directories = {}, [], set()
        forms = QuestionForms()
        expanded = 0
        try:
            with zipfile.ZipFile(io.BytesIO(package)) as archive:
                if len(archive.infolist()) > self.settings.max_files:
                    raise Problem(413, "TOO_MANY_FILES", "Package has too many entries")
                for info in archive.infolist():
                    name = valid_path(info.filename.rstrip("/"))
                    if info.is_dir():
                        continue
                    parents = {str(parent) for parent in PurePosixPath(name).parents}
                    if (
                        name in files
                        or name in directories
                        or parents.intersection(files)
                        or stat.S_ISLNK(info.external_attr >> 16)
                    ):
                        raise Problem(
                            400, "INVALID_PACKAGE", "Conflicting paths and symlinks forbidden"
                        )
                    directories.update(parents)
                    expanded += info.file_size
                    if expanded > self.settings.max_expanded:
                        raise Problem(
                            413, "PACKAGE_TOO_LARGE", "Expanded package exceeds size limit"
                        )
                    data = archive.read(info)
                    target = folder / name
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(data)
                    files[name] = {"sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)}
                    if target.suffix.lower() in {".html", ".htm", ".txt", ".md"}:
                        content = data.decode("utf-8", errors="replace")
                        if target.suffix.lower() in {".html", ".htm"}:
                            forms.page(name, content)
                            parser = Text()
                            parser.feed(content)
                            content = " ".join(parser.parts)
                        text.append(content)
        except (zipfile.BadZipFile, NotImplementedError, RuntimeError) as error:
            raise Problem(400, "INVALID_PACKAGE", f"Cannot read ZIP package: {error}") from error
        if valid_path(entry) not in files or Path(entry).suffix.lower() not in {".html", ".htm"}:
            raise Problem(
                400, "MISSING_ENTRY", "Package must include the declared HTML entry point"
            )
        if forms.problems:
            raise Problem(400, "INVALID_QUESTIONS", "; ".join(forms.problems))
        digest = hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()
        return files, " ".join(" ".join(text).split())[:262144], digest, forms

    def publish(
        self,
        owner,
        package,
        title,
        description="",
        project="",
        entry="index.html",
        artifact_id=None,
        expected=None,
        request_id=None,
        reply_to=None,
    ):
        if reply_to is not None:
            valid_address(reply_to)
        if not title.strip() or len(title) > 200 or len(description) > 4000 or len(project) > 160:
            raise Problem(400, "INVALID_METADATA", "Title, description or project exceeds limits")
        with self.transaction() as db:
            with tempfile.TemporaryDirectory(dir=self.root / "staging") as temp:
                staged = Path(temp) / "files"
                staged.mkdir()
                files, text, digest, forms = self._unpack(package, staged, entry)
                request = [digest, title, description, project, entry, artifact_id, expected]
                fingerprint = hashlib.sha256(
                    json.dumps(request + ([reply_to] if reply_to else [])).encode()
                ).hexdigest()
                if request_id:
                    if len(request_id) > 160:
                        raise Problem(400, "INVALID_REQUEST_ID", "Request ID exceeds size limit")
                    previous = db.execute(
                        "SELECT * FROM requests WHERE owner=? AND key=?", (owner, request_id)
                    ).fetchone()
                    if previous:
                        if previous["fingerprint"] != fingerprint:
                            raise Problem(
                                409, "REQUEST_CONFLICT", "Request ID already used for other content"
                            )
                        response = json.loads(previous["response"])
                        if response["state"] == "deleted":
                            raise Problem(410, "DELETED", "This request's artifact has expired")
                        return self._urls(response)
                now = self.clock()
                if artifact_id:
                    artifact = self._owned(db, artifact_id, owner)
                    if artifact["state"] != "active":
                        raise Problem(409, "REVIVE_FIRST", "Revive this artifact before publishing")
                    if expected != artifact["latest"]:
                        raise Problem(
                            409, "REVISION_CONFLICT", "Fetch the latest revision and retry"
                        )
                    reply_to = reply_to or artifact["reply_to"]
                    self._addressed(forms, reply_to)
                    db.execute(
                        "UPDATE artifacts SET reply_to=? WHERE id=?", (reply_to, artifact_id)
                    )
                    current = self._revision(db, artifact)
                    if (
                        current["hash"] == digest
                        and current["entry"] == entry
                        and artifact["title"] == title
                        and artifact["description"] == description
                        and artifact["project"] == project
                    ):
                        return self._receipt(
                            db, artifact_id, owner, request_id, fingerprint, forms.strays
                        )
                    number = artifact["latest"] + 1
                    db.execute(
                        "UPDATE artifacts SET latest=?,title=?,description=?,project=?,updated=? "
                        "WHERE id=?",
                        (number, title, description, project, now, artifact_id),
                    )
                else:
                    self._addressed(forms, reply_to)
                    artifact_id, number = uuid.uuid4().hex, 1
                    db.execute(
                        "INSERT INTO artifacts(id,owner,title,description,project,latest,"
                        "created,updated,last_used,reply_to) VALUES (?,?,?,?,?,?,?,?,?,?)",
                        (
                            artifact_id,
                            owner,
                            title,
                            description,
                            project,
                            number,
                            now,
                            now,
                            now,
                            reply_to,
                        ),
                    )
                target = self.root / "payloads" / artifact_id / uuid.uuid4().hex
                target.parent.mkdir(exist_ok=True)
                staged.rename(target)
                db.execute(
                    "INSERT INTO revisions VALUES (?,?,?,?,?,?,?,?)",
                    (
                        artifact_id,
                        number,
                        str(target.relative_to(self.root)),
                        entry,
                        digest,
                        now,
                        json.dumps(files),
                        text,
                    ),
                )
                self._event(db, artifact_id)
                self._manifest(db, artifact_id)
                return self._receipt(db, artifact_id, owner, request_id, fingerprint, forms.strays)

    def _addressed(self, forms, reply_to):
        if forms.ids and not reply_to:
            raise Problem(
                400,
                "REPLY_ADDRESS_REQUIRED",
                "This package asks questions, so say which session receives the answers: "
                "publish with --reply-to ADDRESS",
            )

    def _receipt(self, db, artifact_id, owner, request_id, fingerprint, strays):
        response = self._describe(db, artifact_id)
        if strays:
            response["warnings"] = [
                f"{stray}. If it asks the user something, use the question form in the agent "
                "guide, so that the answers reach your session"
                for stray in strays
            ]
        if request_id:
            response["request_id"] = request_id
            db.execute(
                "INSERT INTO requests VALUES (?,?,?,?)",
                (owner, request_id, fingerprint, json.dumps(response)),
            )
        return response

    def copy(self, owner, source_id, number=None, title=None):
        with self.transaction() as db:
            source = self._artifact(db, source_id)
            if source["state"] == "deleted":
                raise Problem(410, "DELETED", "Source payload has expired")
            revision = self._revision(db, source, number)
            artifact_id, now = uuid.uuid4().hex, self.clock()
            target = self.root / "payloads" / artifact_id / uuid.uuid4().hex
            target.parent.mkdir()
            if source["state"] == "archived":
                with self._verified_archive(db, source_id) as restored:
                    shutil.copytree(restored / Path(revision["location"]).name, target)
            else:
                shutil.copytree(self.root / revision["location"], target)
            db.execute(
                "INSERT INTO artifacts(id,owner,title,description,project,latest,created,"
                "updated,last_used,parent_id,parent_revision) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (
                    artifact_id,
                    owner,
                    title or source["title"],
                    source["description"],
                    source["project"],
                    1,
                    now,
                    now,
                    now,
                    source_id,
                    revision["number"],
                ),
            )
            db.execute(
                "INSERT INTO revisions VALUES (?,?,?,?,?,?,?,?)",
                (
                    artifact_id,
                    1,
                    str(target.relative_to(self.root)),
                    revision["entry"],
                    revision["hash"],
                    now,
                    json.dumps(revision["files"]),
                    revision["search_text"],
                ),
            )
            self._event(db, artifact_id)
            self._manifest(db, artifact_id)
            return self._describe(db, artifact_id)

    def lineage(self, artifact_id):
        with self.transaction() as db:
            self._artifact(db, artifact_id)
            ancestors = []
            current = self._artifact(db, artifact_id)
            while current["parent_id"]:
                revision = current["parent_revision"]
                current = self._artifact(db, current["parent_id"])
                ancestors.append({**current, "source_revision": revision})
            children = [
                dict(row)
                for row in db.execute(
                    "SELECT * FROM artifacts WHERE parent_id=? ORDER BY created", (artifact_id,)
                )
            ]
            return {"ancestors": ancestors, "children": children}

    def _serving(self, db, artifact_id):
        artifact = self._artifact(db, artifact_id)
        if artifact["state"] != "active":
            raise Problem(
                410, "NOT_SERVING", f"Artifact is {artifact['state']}; open its portal link"
            )
        return artifact

    def content_path(self, db, artifact_id, number, path):
        artifact = self._serving(db, artifact_id)
        revision = self._revision(db, artifact, number)
        name = valid_path(path or revision["entry"])
        if name not in revision["files"]:
            raise Problem(404, "FILE_NOT_FOUND", "Artifact asset not found")
        return self.root / revision["location"] / name

    def content(self, artifact_id, number, path):
        with self.transaction() as db:
            return self.content_path(db, artifact_id, number, path).read_bytes()

    def export_package(self, artifact_id, number=None):
        with self.transaction() as db:
            artifact = self._serving(db, artifact_id)
            revision = self._revision(db, artifact, number)
            output = io.BytesIO()
            with zipfile.ZipFile(
                output, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9
            ) as package:
                for name in revision["files"]:
                    package.writestr(name, (self.root / revision["location"] / name).read_bytes())
            return revision, output.getvalue()

    def open(self, artifact_id):
        with self.transaction() as db:
            artifact = self._artifact(db, artifact_id)
            if artifact["state"] != "active":
                raise Problem(
                    409, "REVIVE_FIRST", f"Artifact is {artifact['state']}; revive it first"
                )
            db.execute("UPDATE artifacts SET last_used=? WHERE id=?", (self.clock(), artifact_id))

    def pin(self, artifact_id, owner, pinned):
        with self.transaction() as db:
            self._owned(db, artifact_id, owner)
            db.execute("UPDATE artifacts SET pinned=? WHERE id=?", (int(pinned), artifact_id))
            self._event(db, artifact_id)
            self._manifest(db, artifact_id)
            return self._describe(db, artifact_id)

    @contextmanager
    def _verified_archive(self, db, artifact_id, archive_path=None):
        path = archive_path or self.root / "archives" / f"{artifact_id}.tar.zst"
        with tempfile.TemporaryDirectory(dir=self.root / "staging") as temp:
            restored = Path(temp)
            with path.open("rb") as source:
                with zstandard.ZstdDecompressor().stream_reader(source) as decompressed:
                    with tarfile.open(fileobj=decompressed, mode="r|") as archive:
                        archive.extractall(restored, filter="data")
            expected = {}
            for row in db.execute(
                "SELECT location,files FROM revisions WHERE artifact_id=?", (artifact_id,)
            ):
                for name, metadata in json.loads(row["files"]).items():
                    expected[Path(row["location"]).name + "/" + name] = metadata
            actual = {}
            for item in restored.rglob("*"):
                if item.is_symlink():
                    raise Problem(409, "CORRUPT_ARCHIVE", "Archive contains an unexpected symlink")
                if item.is_file():
                    data = item.read_bytes()
                    actual[item.relative_to(restored).as_posix()] = {
                        "sha256": hashlib.sha256(data).hexdigest(),
                        "bytes": len(data),
                    }
            if actual != expected:
                raise Problem(
                    409, "CORRUPT_ARCHIVE", "Archive does not match immutable revision hashes"
                )
            yield restored

    def _archive(self, db, artifact_id):
        folder = self.root / "payloads" / artifact_id
        target = self.root / "archives" / f"{artifact_id}.tar.zst"
        pending = target.with_suffix(".pending")
        with pending.open("wb") as output:
            with zstandard.ZstdCompressor(level=3).stream_writer(output) as compressed:
                with tarfile.open(fileobj=compressed, mode="w|") as archive:
                    archive.add(folder, arcname=".")
        with self._verified_archive(db, artifact_id, pending):
            pending.replace(target)

    def revive(self, artifact_id, owner):
        with self.transaction() as db:
            artifact = self._owned(db, artifact_id, owner)
            if artifact["state"] == "archived":
                target = self.root / "payloads" / artifact_id
                with self._verified_archive(db, artifact_id) as restored:
                    if target.exists():
                        shutil.rmtree(target)
                    shutil.move(restored, target)
            db.execute(
                "UPDATE artifacts SET state='active',last_used=? WHERE id=?",
                (self.clock(), artifact_id),
            )
            self._event(db, artifact_id)
            self._manifest(db, artifact_id)
            return self._describe(db, artifact_id)

    def _transition(self, db, artifact_id, state):
        if state == "archived":
            self._archive(db, artifact_id)
        if state == "deleted":
            db.execute(
                "UPDATE requests SET response=? WHERE json_extract(response,'$.id')=?",
                (json.dumps({"id": artifact_id, "state": "deleted"}), artifact_id),
            )
            db.execute(
                "UPDATE revisions SET search_text='',files='{}' WHERE artifact_id=?",
                (artifact_id,),
            )
            db.execute(
                "UPDATE artifacts SET description='',project='',reply_to=NULL WHERE id=?",
                (artifact_id,),
            )
            db.execute("DELETE FROM submissions WHERE artifact_id=?", (artifact_id,))
            db.execute("DELETE FROM attachments WHERE artifact_id=?", (artifact_id,))
        db.execute("UPDATE artifacts SET state=? WHERE id=?", (state, artifact_id))
        self._event(db, artifact_id)
        self._manifest(db, artifact_id)

    def archive(self, artifact_id, owner):
        with self.transaction() as db:
            artifact = self._owned(db, artifact_id, owner)
            if artifact["state"] != "archived":
                self._transition(db, artifact_id, "archived")
        with self.transaction() as db:
            self._reconcile(db)
            return self._describe(db, artifact_id)

    def delete(self, artifact_id, owner):
        with self.transaction() as db:
            self._owned(db, artifact_id, owner)
            self._transition(db, artifact_id, "deleted")
        with self.transaction() as db:
            self._reconcile(db)
            return self._describe(db, artifact_id)

    def gc(self):
        changes = []
        with self.transaction() as db:
            for row in db.execute("SELECT * FROM artifacts WHERE pinned=0 AND state!='deleted'"):
                artifact = dict(row)
                age = (self.clock() - artifact["last_used"]) / 86400
                state = (
                    "deleted"
                    if age >= self.settings.delete_days
                    else "archived"
                    if age >= self.settings.archive_days or artifact["state"] == "archived"
                    else "dormant"
                    if age >= self.settings.dormant_days
                    else "active"
                )
                if state == artifact["state"]:
                    continue
                artifact_id = artifact["id"]
                self._transition(db, artifact_id, state)
                changes.append({"id": artifact_id, "state": state})
            db.execute(
                "DELETE FROM attachments WHERE sent=0 AND created<?",
                (self.clock() - UNSENT_ATTACHMENT_DAYS * 86400,),
            )
        with self.transaction() as db:
            self._reconcile(db)
        return changes

    def feed(self, after=0, limit=100):
        with self.transaction() as db:
            rows = db.execute(
                "SELECT * FROM events WHERE sequence>? ORDER BY sequence LIMIT ?",
                (after, limit + 1),
            ).fetchall()
            items = [
                {
                    "sequence": row["sequence"],
                    "artifact": self._describe(db, row["artifact_id"], include_text=True),
                }
                for row in rows[:limit]
            ]
            return {
                "items": items,
                "instance_id": db.execute(
                    "SELECT value FROM settings WHERE key='instance_id'"
                ).fetchone()[0],
                "cursor": items[-1]["sequence"] if items else after,
                "has_more": len(rows) > limit,
            }
