import json

from artiport.store import Problem

MAX_TEXT = 65536
RETRY_SECONDS, MAX_RETRY_SECONDS = 15, 300


class Answers:
    """What the signed-in person sent from an artifact, until its agent session has it."""

    def __init__(self, store):
        self.store = store

    def submit(self, artifact_id, revision, expected, text, answers):
        with self.store.transaction() as db:
            artifact = self.store._serving(db, artifact_id)
            self.store._revision(db, artifact, revision)
            now = self.store.clock()
            latest = db.execute(
                "SELECT coalesce(max(number),0) FROM submissions WHERE artifact_id=?",
                (artifact_id,),
            ).fetchone()[0]
            if latest != expected:
                raise Problem(
                    409,
                    "ANSWERS_CHANGED",
                    "Another window sent answers first. Check the updated text, then press Send",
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

    def listing(self, artifact_id):
        with self.store.transaction() as db:
            artifact = self.store._artifact(db, artifact_id)
            return {
                "id": artifact_id,
                "title": artifact["title"],
                "reply_to": artifact["reply_to"],
                "items": [
                    {**dict(row), "answers": json.loads(row["answers"])}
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
