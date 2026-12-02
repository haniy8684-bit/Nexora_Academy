"""Render a local, read-only Arabic report from a consistent database view."""
import html
from pathlib import Path

from .policy import ROLES, require
from .runtime import resources
from .storage import one, verify

STATE = {"queued": "في الانتظار", "running": "قيد التنفيذ", "failed": "متعثرة",
         "review": "قيد التدقيق", "correction": "تحتاج إلى تصحيح", "approved": "معتمدة داخلياً"}


def dashboard(engine, token):
    db = engine.db
    db.execute("BEGIN")
    try:
        require(engine.authenticate(token)["role"] in {"founder", "executive", "resources", "academic"},
                "Dashboard access denied")
        head = verify(db)
        paused = one(db, "SELECT stopped FROM control")[0]
        counts = db.execute("SELECT state,count(*) FROM tasks GROUP BY state").fetchall()
        ready = [r[0] for r in engine.ready()]
        briefs = db.execute("""SELECT b.subject,b.grade,b.track,b.goal,t.id,t.state,t.revision
            FROM briefs b LEFT JOIN tasks t ON t.brief=b.id ORDER BY b.rowid,t.rowid""").fetchall()
        actors = dict(db.execute("SELECT role,count(*) FROM actors WHERE active=1 GROUP BY role"))
    finally:
        db.rollback()
    def cells(values):
        return "<tr>" + "".join("<td>" + html.escape(str(v)) + "</td>" for v in values) + "</tr>"
    stats = resources(engine.root)
    def mib(field):
        value = stats[field]
        return "غير متاح" if value is None else str(value // (1024 ** 2)) + " MiB"
    template = Path(__file__).with_name("dashboard_ar.html").read_text(encoding="utf-8")
    import string
    return string.Template(template).substitute(
        status="متوقف طارئاً" if paused else "متاح للمهام المحلية",
        counts=" · ".join(f"{STATE[s]} ({n})" for s, n in counts) or "لم تُسجّل مهام",
        ready="، ".join(ready) or "لا توجد مهام جاهزة",
        rows="".join(cells((*r[:4], r[4] or "—", STATE.get(r[5], "دون مهمة"), r[6] or 0)) for r in briefs),
        roles="".join(cells((ar, actors.get(key, 0))) for key, ar in ROLES.items()),
        head=head, ram=mib("available_ram_bytes"), disk=mib("free_disk_bytes"), cpus=stats["logical_cpus"])
