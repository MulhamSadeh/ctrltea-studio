from __future__ import annotations

import json
import logging
import threading
import traceback
from contextvars import copy_context
from . import persistence, accounts

from . import store
from .author_validation import AuthoringValidationError
from .sources import extract
from .exporter import export_lecture


class Worker:
    def __init__(self):
        self.stop_event = threading.Event()
        self.thread = threading.Thread(
            target=copy_context().run,
            args=(self.run,),
            daemon=True,
            name="ctrltea-worker",
        )

    def start(self):
        self.guard = (
            persistence.worker_guard("authenticated" if accounts.enabled() else None)
            if persistence.backend() == "postgres"
            else None
        )
        try:
            if self.guard and not accounts.enabled():
                with store.connect() as db:
                    db.execute(
                        "UPDATE jobs SET status='queued',updated=? WHERE status='running'",
                        (store.now(),),
                    )
            elif self.guard:
                with accounts.db() as con:
                    spaces = con.execute(
                        "SELECT DISTINCT workspace_id AS id FROM jobs WHERE status='running'"
                    ).fetchall()
                privilege = accounts.admin_scope.set(True)
                try:
                    for space in spaces:
                        with store.workspace(space["id"]), store.connect() as db:
                            db.execute(
                                "UPDATE jobs SET status='queued',updated=? WHERE status='running'",
                                (store.now(),),
                            )
                finally:
                    accounts.admin_scope.reset(privilege)
            self.thread.start()
        except BaseException:
            if self.guard:
                self.guard.close()
            raise

    def run(self):
        try:
            self.loop()
        finally:
            if self.guard:
                self.guard.close()

    def stop(self):
        self.stop_event.set()
        self.thread.join(timeout=3)

    def progress(self, jid, value):
        with store.connect() as db:
            db.execute(
                "UPDATE jobs SET progress=?,updated=? WHERE id=?",
                (value, store.now(), jid),
            )

    def loop(self):
        while not self.stop_event.wait(0.25):
            if accounts.enabled():
                with accounts.db() as con:
                    spaces = con.execute(
                        "SELECT DISTINCT j.workspace_id AS id FROM jobs j JOIN workspaces w ON w.id=j.workspace_id WHERE j.status='queued' AND w.state IN ('private','unclaimed') ORDER BY id"
                    ).fetchall()
                privilege = accounts.admin_scope.set(True)
                try:
                    for space in spaces:
                        if self.stop_event.is_set():
                            break
                        with store.workspace(space["id"]):
                            self.step()
                finally:
                    accounts.admin_scope.reset(privilege)
            else:
                self.step()

    def step(self):
        with store.transaction() as db:
            query = (
                "SELECT *, requested_by AS job_actor FROM jobs"
                if accounts.enabled()
                else "SELECT * FROM jobs"
            )
            row = db.execute(
                query + " WHERE status='queued' ORDER BY created LIMIT 1"
            ).fetchone()
            if not row:
                return
            row = self.claim(db, row)
        self.perform(row)

    @staticmethod
    def claim(db, row):
        row = dict(row)
        db.execute(
            "UPDATE jobs SET status='running',updated=? WHERE id=?",
            (store.now(), row["id"]),
        )
        local = persistence.backend() == "sqlite"
        if local:
            from . import production

            db.execute(
                "INSERT OR IGNORE INTO work_clock(job_id) VALUES (?)", (row["id"],)
            )
            db.execute(
                "UPDATE work_clock SET started=? WHERE job_id=?",
                (store.now(), row["id"]),
            )
            lease = (
                (production.checkpoints.lookup(row["id"]) or production.review_checkpoints.lookup(row["id"]))
                if row["kind"] == "generation"
                else None
            )
            if lease:
                row["attempt"] = lease["attempt_id"]
        return row

    def perform(self, row, *, inline=False):
        local = persistence.backend() == "sqlite"
        if local:
            from . import production
        try:
            if accounts.enabled():
                current = accounts.job_principal(row.get("job_actor"))
                from .access import can

                cid = store.lecture(row["lecture_id"])["course_id"]
                permission = (
                    "lectures.export" if row["kind"] == "export" else "sources.extract"
                )
                if not can(
                    current,
                    permission,
                    persistence.workspace_id(),
                    row["lecture_id"],
                    cid,
                ):
                    raise ValueError("لم تعد المهمة مخوّلة لهذا الحساب")
            payload = json.loads(row["payload"])
            progress = lambda n: self.progress(row["id"], n)
            if local and row["kind"] in ("batch", "generation"):
                result = production.execute(row, payload)
            elif row["kind"] == "extract":
                result = extract(payload["source_id"], progress)
            elif row["kind"] == "export":
                result = export_lecture(
                    row["lecture_id"], payload.get("draft", False), progress
                )
            else:
                raise ValueError("نوع مهمة غير مدعوم")
            if accounts.enabled():
                current = accounts.job_principal(row.get("job_actor"))
                if not can(
                    current,
                    permission,
                    persistence.workspace_id(),
                    row["lecture_id"],
                    cid,
                ):
                    raise ValueError("سُحبت صلاحية المهمة قبل إتمامها")
            with store.transaction() as db:
                if persistence.backend() == "postgres":
                    if row["kind"] == "export":
                        for path in (
                            store.DATA / "exports" / result["export_id"]
                        ).iterdir():
                            if path.is_file():
                                store.record_asset(path, row["lecture_id"])
                    else:
                        store.record_asset(
                            store.source_path(payload["source_id"]), row["lecture_id"]
                        )
                if local:
                    production.running(db, row["id"], row.get("attempt"))
                    if row.get("attempt"):
                        if production.checkpoints.lookup(row["id"]):
                            production.check_author(row, payload)
                            db.execute("""UPDATE author_runs SET status='pending' WHERE id=(
                                SELECT run_id FROM author_plans WHERE job_id=?)""", (row["id"],))
                            db.execute("UPDATE studio_runs SET result=? WHERE id=?",
                                       (json.dumps(result["output"]), row.get("log_id")))
                        elif production.review_checkpoints.lookup(row["id"]):
                            production.check_review(row, payload)
                            output = result["output"]
                            db.execute(
                                "INSERT OR REPLACE INTO studio_runs VALUES(?,?,?,?,?,?,?,?,?,?)",
                                (
                                    output["id"],
                                    "review",
                                    payload["destination"].split("|")[1],
                                    row["lecture_id"],
                                    str(payload["data"]["revision"]),
                                    store.now(),
                                    0,
                                    None,
                                    "null",
                                    json.dumps(output, ensure_ascii=False),
                                ),
                            )
                    production.finish(db, row["id"])
                db.execute(
                    "UPDATE jobs SET status='done',result=?,progress=100,updated=? WHERE id=?",
                    (json.dumps(result, ensure_ascii=False), store.now(), row["id"]),
                )
            return result
        except Exception as e:
            if row["kind"] == "export":
                # Exception messages may contain private lecture content.
                frames = traceback.extract_tb(e.__traceback__)
                logging.error(
                    "Export job %s failed (%s): %s",
                    row["id"], type(e).__name__,
                    " -> ".join(f"{frame.name}:{frame.lineno}" for frame in frames),
                )
            with store.transaction() as db:
                if local:
                    try:
                        production.running(db, row["id"], row.get("attempt"))
                    except production.Stopped:
                        if inline:
                            raise store.Conflict("أوقفت المهمة.")
                        return
                    if row.get("attempt"):
                        try:
                            if production.checkpoints.lookup(row["id"]):
                                production.check_author(row, payload)
                            elif production.review_checkpoints.lookup(row["id"]):
                                production.check_review(row, payload)
                        except store.Conflict as stale:
                            e = stale
                    production.finish(db, row["id"])
                if local and row["kind"] == "generation" and isinstance(e, AuthoringValidationError):
                    failure = production.quarantine(db, row, e)
                else:
                    failure = {
                        "message": production.message(e) if local else str(e),
                        "code": getattr(e, "code", "job_failed") if local and isinstance(getattr(e, "code", None), str) else "job_failed",
                    }
                db.execute(
                    "UPDATE jobs SET status='failed',error=?,updated=? WHERE id=?",
                    (
                        json.dumps(failure, ensure_ascii=False),
                        store.now(),
                        row["id"],
                    ),
                )
            if inline:
                raise e


def _enqueue(lid, kind, payload):
    # One pending extraction per source; duplicate export clicks share the job.
    existing = store.all_rows(
        "SELECT * FROM jobs WHERE lecture_id=? AND kind=? AND status IN ('queued','running')",
        (lid, kind),
    )
    encoded = json.dumps(payload, sort_keys=True)
    for j in existing:
        if j["payload"] == encoded and (
            not accounts.enabled()
            or j.get("requested_by") == accounts.actor.get()["id"]
        ):
            return j
    jid = store.uid()
    with store.connect() as db:
        db.execute(
            "INSERT INTO jobs(id,lecture_id,kind,status,payload,created,updated) VALUES(?,?,?,?,?,?,?)",
            (jid, lid, kind, "queued", encoded, store.now(), store.now()),
        )
    if accounts.enabled():
        with store.connect() as db:
            db.execute(
                "UPDATE jobs SET requested_by=? WHERE id=?",
                (accounts.actor.get()["id"], jid),
            )
    return store.one("SELECT * FROM jobs WHERE id=?", (jid,))


def enqueue(lid, kind, payload):
    with store.transaction() as db:
        suffix = " FOR UPDATE" if persistence.backend() == "postgres" else ""
        if not db.execute(
            "SELECT id FROM lectures WHERE id=?" + suffix, (lid,)
        ).fetchone():
            raise LookupError("المحاضرة غير موجودة")
        return _enqueue(lid, kind, payload)
