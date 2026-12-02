"""Offline, read-only NSSEC dashboard. Case visibility follows the inspection policy."""
from html import escape
from pathlib import Path
from string import Template

from . import council
from .council_roles import PROPOSED, SEATS
from .dashboard import STATE
from .policy import require
from .storage import one, verify


def case_panel(db, actor, case, active):
    task, revision = case["id"], case["revision"]
    dossier = council.dossier(db, actor, task, revision)
    title = f"<h3>{escape(case['subject'])} · النسخة {revision}</h3>"
    summary = f"<p>المهمة <code>{escape(task)}</code> · {STATE[case['state']]}</p>"
    if "roster" not in dossier:
        return title + summary + "<p>لم تُسجّل خطة مراجعة لهذه النسخة بعد.</p>"
    findings = {f["role"]: f for f in dossier["findings"]}
    blind = actor["role"] in {"nssec_review_a", "nssec_review_b"} and actor["role"] not in findings
    rows = []
    for role, member in dossier["roster"].items():
        finding = findings.get(role)
        status = "بانتظار الدليل"
        if member not in active:
            status = "الهوية مسحوبة"
        elif finding:
            status = "موافقة مسجلة" if finding["verdict"] == "pass" else "أعيد للتصحيح"
        elif blind and SEATS[role].stage == "review" and role != actor["role"]:
            status = "محجوب حتى تسجيل حكمك"
        proof = escape(finding["evidence"]) if finding else "—"
        rows.append(f"<tr><th scope='row'>{SEATS[role].arabic}</th><td>{status}</td><td>{proof}</td></tr>")
    signed = {(r["domain"], r["stage"]) for r in db.execute("""
        SELECT domain,stage FROM reviews JOIN actors ON actors.id=reviews.actor
        WHERE task=? AND revision=? AND verdict='pass' AND active=1""", (task, revision))}
    gates = []
    for domain, name in (("technical", "التقنية"), ("security", "الأمنية")):
        for stage, label in (("simulation", "الفحص"), ("expert", "مراجعة الخبير")):
            state = "مكتمل" if (domain, stage) in signed else "معلّق"
            gates.append(f"{label} · البوابة {name}: {state}")
    planner = "تكليف فعّال" if dossier["planner"] in active else "سُحب تفويض صاحب الخطة"
    return (title + summary + f"<p>{planner} · {escape(dossier['rationale'])}</p>"
            + "<p>" + " | ".join(gates) + "</p>"
            + "<table><thead><tr><th>المقعد</th><th>حالة التوقيع الحالية</th><th>الدليل المسجل</th></tr></thead>"
            + "<tbody>" + "".join(rows) + "</tbody></table>")


def council_dashboard(engine, token):
    db = engine.db
    db.execute("BEGIN")
    try:
        actor = engine.authenticate(token)
        role = actor["role"]
        require(role == "founder" or role in SEATS, "Council dashboard access denied")
        head = verify(db)
        stopped = one(db, "SELECT stopped FROM control")[0]
        active = {r[0] for r in db.execute("SELECT id FROM actors WHERE active=1")}
        cases = []
        if council.installed(db):
            for case in db.execute("""SELECT t.id,t.state,t.revision,b.subject FROM nssec_cases c
                       JOIN tasks t ON t.id=c.task JOIN briefs b ON b.id=t.brief ORDER BY t.rowid"""):
                if role == "founder" or council.may_read(db, actor, case["id"], case["revision"]):
                    cases.append("<article>" + case_panel(db, actor, case, active) + "</article>")
    finally:
        db.rollback()
    label = "المؤسس" if role == "founder" else SEATS[role].arabic
    catalog = "".join(f"<li>{seat.arabic}" + (" (مقترح)" if key in PROPOSED else "") + "</li>"
                      for key, seat in SEATS.items())
    template = Path(__file__).with_name("council_dashboard_ar.html").read_text(encoding="utf-8")
    return Template(template).substitute(role=label, status="الإيقاف الطارئ مفعّل" if stopped else "المحرك متاح",
                                         cases="".join(cases) or "<p>لا توجد قضايا متاحة لهذه الهوية.</p>",
                                         catalog=catalog, head=head)
