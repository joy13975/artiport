import json
import re
import secrets
from pathlib import PurePosixPath

from artiport.store import Problem

MAX_TEXT = 65536
MAX_FILES = 20
# A page script can attach files without the person's click, so what waits unsent is bounded.
UNSENT_ATTACHMENTS = 8
_UNSAFE = re.compile(r"[\x00-\x1f\x7f]")
_TYPE = re.compile(r"[a-z0-9][a-z0-9.+-]*/[a-z0-9][a-z0-9.+-]*")
RETRY_SECONDS, MAX_RETRY_SECONDS = 15, 300


class Answers:
    """What the signed-in person sent from an artifact, until its agent session has it."""

    def __init__(self, store):
        self.store = store

    def attach(self, artifact_id, name, kind, staged, size):
        """Keeps a file the person attached to an answer; it reaches the agent once sent."""
        name = _UNSAFE.sub("_", PurePosixPath(name.replace("\\", "/")).name).strip()[:120]
        kind = kind.split(";")[0].strip().lower()
        record = {
            "id": secrets.token_hex(16),
            "name": name or "file",
            "type": kind if _TYPE.fullmatch(kind) else "application/octet-stream",
            "size": size,
        }
        with self.store.transaction() as db:
            self.store._serving(db, artifact_id)
            waiting = db.execute(
                "SELECT coalesce(sum(size),0) FROM attachments WHERE artifact_id=? AND sent=0",
                (artifact_id,),
            ).fetchone()[0]
            limit = UNSENT_ATTACHMENTS * self.store.settings.max_attachment
            if waiting + size > limit:
                raise Problem(
                    413,
                    "TOO_MANY_UNSENT_FILES",
                    f"Send or remove attached files first; at most {limit // 2**20} MB wait unsent",
                )
            db.execute(
                "INSERT INTO attachments(id,artifact_id,name,type,size,created) "
                "VALUES (:id,:artifact_id,:name,:type,:size,:created)",
                {**record, "artifact_id": artifact_id, "created": self.store.clock()},
            )
            target = self.store.root / "attachments" / artifact_id / record["id"]
            target.parent.mkdir(exist_ok=True)
            staged.replace(target)
        return record

    def attachment(self, artifact_id, file_id):
        with self.store.transaction() as db:
            row = db.execute(
                "SELECT name FROM attachments WHERE artifact_id=? AND id=?",
                (artifact_id, file_id),
            ).fetchone()
        if row is None:
            raise Problem(404, "NOT_FOUND", "Attached file not found")
        return self.store.root / "attachments" / artifact_id / file_id, row["name"]

    def submit(self, artifact_id, revision, expected, text, answers):
        with self.store.transaction() as db:
            artifact = self.store._serving(db, artifact_id)
            self.store._revision(db, artifact, revision)
            for answer in answers:
                answer["files"] = [
                    self._sent(db, artifact_id, item["id"]) for item in answer["files"]
                ]
            now = self.store.clock()
            latest = db.execute(
                "SELECT coalesce(max(number),0) FROM submissions WHERE artifact_id=?",
                (artifact_id,),
            ).fetchone()[0]
            if latest != expected:
                raise Problem(
                    409,
                    "ANSWERS_CHANGED",
                    "Another window sent answers first",
                )
            db.execute(
                "INSERT INTO submissions(artifact_id,number,revision,text,answers,created,retry_at)"
                " VALUES (?,?,?,?,?,?,?)",
                (artifact_id, latest + 1, revision, text, json.dumps(answers), now, now),
            )
            db.execute(
                "UPDATE submissions SET attempts=0,retry_at=? "
                "WHERE artifact_id=? AND delivered IS NULL",
                (now, artifact_id),
            )
        return self.listing(artifact_id)

    def _sent(self, db, artifact_id, file_id):
        row = db.execute(
            "SELECT id,name,type,size FROM attachments WHERE artifact_id=? AND id=?",
            (artifact_id, file_id),
        ).fetchone()
        if row is None:
            raise Problem(
                400, "FILE_GONE", "An attached file is gone; remove it and attach it again"
            )
        db.execute("UPDATE attachments SET sent=1 WHERE id=?", (file_id,))
        return dict(row)

    def listing(self, artifact_id):
        with self.store.transaction() as db:
            artifact = self.store._artifact(db, artifact_id)
            return {
                "id": artifact_id,
                "title": artifact["title"],
                "reply_to": artifact["reply_to"],
                "items": [
                    {
                        **dict(row),
                        # Answers sent before attachments existed have no files.
                        "answers": [{"files": [], **item} for item in json.loads(row["answers"])],
                    }
                    for row in db.execute(
                        "SELECT number,revision,text,answers,created,delivered,error "
                        "FROM submissions WHERE artifact_id=? ORDER BY number",
                        (artifact_id,),
                    )
                ],
            }

    def pending(self):
        with self.store.transaction() as db:
            # Only the oldest per artifact, so a changed answer cannot overtake the first one.
            rows = db.execute(
                "SELECT s.artifact_id AS id,min(s.number) AS number,s.text,s.retry_at,"
                "a.title,a.reply_to FROM submissions s JOIN artifacts a ON a.id=s.artifact_id "
                "WHERE s.delivered IS NULL AND a.reply_to IS NOT NULL GROUP BY s.artifact_id"
            )
            now = self.store.clock()
            return [dict(row) for row in rows if row["retry_at"] <= now]

    def settle(self, artifact_id, number, error):
        with self.store.transaction() as db:
            row = db.execute(
                "SELECT attempts FROM submissions WHERE artifact_id=? AND number=?",
                (artifact_id, number),
            ).fetchone()
            if row is None:
                raise Problem(404, "NOT_FOUND", "Answers not found")
            now = self.store.clock()
            wait = min(RETRY_SECONDS * 2 ** min(row["attempts"], 10), MAX_RETRY_SECONDS)
            db.execute(
                "UPDATE submissions SET delivered=?,error=?,attempts=attempts+1,retry_at=? "
                "WHERE artifact_id=? AND number=?",
                (None if error else now, error, now + wait, artifact_id, number),
            )
