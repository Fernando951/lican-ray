#!/usr/bin/env python3
"""build_digest.py — computes digest.json and alerts.json for the Lican Ray orchard CWD.

Reads state.json from this repo (moved here from the secret Gist on 2026-09-28) and writes
digest.json and alerts.json. If state.json is missing, it is copied once from the Gist.
Runs (a) in Claude's sandbox after every data change and (b) every day in GitHub Actions
(.github/workflows/weekly-digest.yml), so the emails never read a stale summary.

The email goes out on the 1st and the 16th. Its text is ready to send in digest.json, under
"half_months": one entry for the current half month and one for the next, so the right one is there
even if the last run was the day before.

IMPORTANT: index.html has its own copy of this logic in JavaScript. The two do not share code.
If you change due dates, status thresholds, sorting or grouping here, change index.html too.
"""
import json, os, sys, urllib.request, urllib.error
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

GIST_ID = "fb784b2ee123ed26dbd339f003984d65"
DASHBOARD = "https://fernando951.github.io/lican-ray/"
HALF_VIEW = DASHBOARD + "?vista=quincena"
DONE_RECENT_DAYS = 14
HORIZON_DAYS = 30
MONTHS = ["ene","feb","mar","abr","may","jun","jul","ago","sep","oct","nov","dic"]
MONTHS_LONG = ["enero","febrero","marzo","abril","mayo","junio","julio","agosto","septiembre","octubre",
               "noviembre","diciembre"]
STATUS_RANK = {"overdue": 0, "soon": 1, "ok": 2, "asneeded": 2}


def fetch_state():
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "lican-ray-digest"}
    tok = os.environ.get("GH_TOKEN")
    if tok:
        headers["Authorization"] = "Bearer " + tok
    ts = int(datetime.now().timestamp())
    url = f"https://api.github.com/gists/{GIST_ID}?t={ts}"
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=30) as r:
            g = json.load(r)
    except urllib.error.HTTPError:
        # API refused (e.g. rate limit): fall back to the Gist's raw file
        raw = f"https://gist.githubusercontent.com/Fernando951/{GIST_ID}/raw/state.json?t={ts}"
        with urllib.request.urlopen(urllib.request.Request(raw, headers={"User-Agent": "lican-ray-digest"}), timeout=30) as r:
            return json.load(r)
    f = g["files"]["state.json"]
    if f.get("truncated"):
        with urllib.request.urlopen(urllib.request.Request(f["raw_url"], headers=headers), timeout=30) as r:
            return json.load(r)
    return json.loads(f["content"])


def mkdate(y, m, d):
    try:
        return date(y, m, d)
    except ValueError:  # 29 Feb in a non-leap year
        return date(y, m, 28)


def fmt(d):
    return f"{d.day} {MONTHS[d.month-1]} {d.year}"


def occurrence(sch, y):
    if sch["type"] == "date":
        s = mkdate(y, sch["month"], sch["day"])
        return s, s
    s = mkdate(y, sch["start"]["month"], sch["start"]["day"])
    e = mkdate(y, sch["end"]["month"], sch["end"]["day"])
    if e < s:
        e = mkdate(y + 1, sch["end"]["month"], sch["end"]["day"])
    return s, e


def in_season(active, d):
    s, e = occurrence({"type": "window", **active}, d.year)
    s0, e0 = occurrence({"type": "window", **active}, d.year - 1)
    return s <= d <= e or s0 <= d <= e0


def next_season_start(active, d):
    for y in (d.year, d.year + 1):
        s, _ = occurrence({"type": "window", **active}, y)
        if s >= d:
            return s
    return d


def compute(task, state, today):
    st = state["settings"]
    co = task.get("coming_up_days", st["coming_up_days"])
    od = task.get("overdue_days", st["overdue_days"])
    track = date.fromisoformat(task.get("tracking_start") or st.get("tracking_start", "1900-01-01"))
    entries = [e for e in state.get("log", []) if e["task"] == task["id"]]
    dues = {e.get("due") for e in entries}
    done = sorted(date.fromisoformat(e["done"]) for e in entries if not e.get("skipped"))
    last_done = done[-1] if done else None
    sch = task["schedule"]

    if sch["type"] == "interval":
        every = sch["every_days"]
        nd = last_done + timedelta(days=every) if last_done else max(today, track)
        if sch.get("active") and not in_season(sch["active"], nd):
            nd = next_season_start(sch["active"], nd)
        cur_s = cur_e = nd
        period_start = last_done or (nd - timedelta(days=every))
    else:
        occ = [occurrence(sch, y) for y in range(today.year - 2, today.year + 3)]
        handled = lambda o: o[0].isoformat() in dues or o[0] < track
        prev = [o for o in occ if o[0] <= today]
        prev = prev[-1] if prev else None
        nxt = [o for o in occ if o[0] > today and o[0] >= track][0]
        cur = prev if (prev and not handled(prev)) else nxt
        cur_s, cur_e = cur
        i = occ.index(cur)
        period_start = occ[i - 1][0]

    if task.get("optional"):
        status = "asneeded"
    elif today > cur_e + timedelta(days=od):
        status = "overdue"
    elif today >= cur_s - timedelta(days=co):
        status = "soon"
    else:
        status = "ok"
    return {
        "id": task["id"], "crop": task.get("crop"), "name": task["name"], "category": task.get("category"),
        "status": status, "due": cur_s, "due_end": cur_e, "last_done": last_done,
        "days_until": (cur_s - today).days, "days_overdue": (today - cur_e).days,
        "period_start": period_start,
    }


def sort_key(c):
    if c["status"] == "overdue":
        return (0, -c["days_overdue"], c["name"])
    return (STATUS_RANK[c["status"]], c["due"].toordinal(), c["name"])


def dose_text(task):
    d = task.get("dose")
    if not d:
        return None
    if isinstance(d, str):
        return d
    parts = []
    if "viejos" in d:
        parts.append("Viejos: " + d["viejos"])
    if "nuevos" in d:
        parts.append(("Nuevos: " if "viejos" in d else "Solo nuevos: ") + d["nuevos"])
    return "\n".join(parts)


def when_text(c, today):
    if c["status"] == "overdue":
        return f"vencida hace {c['days_overdue']} días (tocaba {fmt(c['due'])})"
    n = c["days_until"]
    if n > 1:
        return f"en {n} días ({fmt(c['due'])})"
    if n == 1:
        return "mañana"
    if n == 0:
        return "hoy"
    return f"tocaba el {fmt(c['due'])}"


def build(state, today):
    tasks = {t["id"]: t for t in state["tasks"]}
    names = {t["id"]: t["name"] for t in state.get("retired_tasks", []) + state["tasks"]}
    comp = sorted((compute(t, state, today) for t in state["tasks"]), key=sort_key)

    def item(c):
        t = tasks[c["id"]]
        return {"task": c["id"], "crop": c["crop"], "name": c["name"], "status": c["status"],
                "due": c["due"].isoformat(), "due_end": c["due_end"].isoformat(),
                "when": when_text(c, today), "dose": dose_text(t), "trigger": t.get("trigger")}

    overdue = [dict(item(c), days_overdue=c["days_overdue"]) for c in comp if c["status"] == "overdue"]
    upcoming = [dict(item(c), days_until=c["days_until"]) for c in comp
                if c["status"] != "overdue" and c["days_until"] <= HORIZON_DAYS]

    recent = []
    for e in sorted(state.get("log", []), key=lambda e: e["done"], reverse=True):
        dd = date.fromisoformat(e["done"])
        if (today - dd).days <= DONE_RECENT_DAYS and dd <= today:
            recent.append({"task": e["task"], "name": names.get(e["task"], e["task"]),
                           "done": e["done"], "skipped": bool(e.get("skipped")), "note": e.get("note", "")})

    issues = [i for i in state.get("issues", []) if i.get("status") in ("open", "evaluate")]
    issues.sort(key=lambda i: (0 if i["status"] == "open" else 1, i.get("opened", "")))

    notes = []
    for m in state.get("milestones", []):
        for y in (today.year - 1, today.year):
            s, e = occurrence({"type": "window", "start": m["start"], "end": m["end"]}, y)
            if e >= today and s <= today + timedelta(days=HORIZON_DAYS):
                rng = fmt(s) if s == e else f"{s.day} {MONTHS[s.month-1]} – {fmt(e)}"
                notes.append(f"{m['name']}: {rng}")
    seasonal = "; ".join(notes) or None

    digest = {"generated_at": today.isoformat(), "dashboard": DASHBOARD, "name": "Huerto Lican Ray",
              "overdue": overdue, "due_next_30_days": upcoming, "done_recently": recent,
              "open_issues": issues, "seasonal_note": seasonal}

    alerts = []
    for c in comp:
        t = tasks[c["id"]]
        in_window = c["due"] <= today <= c["due_end"] + timedelta(
            days=t.get("overdue_days", state["settings"]["overdue_days"]))
        if c["status"] == "overdue" or (in_window and c["status"] in ("soon", "asneeded")):
            alerts.append(item(c))
    alerts_doc = {"generated_at": today.isoformat(), "dashboard": DASHBOARD, "name": "Huerto Lican Ray",
                  "items": alerts}
    return digest, alerts_doc


# ---------- Half-month email (plain text) ----------
def half_month(d):
    """The half month that holds d: 1-15 or 16-end of month."""
    if d.day <= 15:
        return d.replace(day=1), d.replace(day=15)
    next_month = (d.replace(day=28) + timedelta(days=4)).replace(day=1)
    return d.replace(day=16), next_month - timedelta(days=1)


def span(s, e):
    if s == e:
        return f"{s.day} {MONTHS[s.month-1]}"
    if (s.year, s.month) == (e.year, e.month):
        return f"{s.day} al {e.day} {MONTHS[e.month-1]}"
    return f"{s.day} {MONTHS[s.month-1]} al {e.day} {MONTHS[e.month-1]}"


def pending_in(task, state, start, end, today):
    """Occurrences of task that touch [start, end] and are not in the log."""
    sch = task["schedule"]
    if sch["type"] == "interval":
        c = compute(task, state, today)
        return [(c["due"], c["due_end"])] if start <= c["due"] <= end else []
    track = date.fromisoformat(task.get("tracking_start") or state["settings"].get("tracking_start", "1900-01-01"))
    dues = {e.get("due") for e in state.get("log", []) if e["task"] == task["id"]}
    occ = [occurrence(sch, y) for y in range(start.year - 1, end.year + 1)]
    return [(s, e) for s, e in occ if s <= end and e >= start and s >= track and s.isoformat() not in dues]


def half_month_email(state, start, end, today):
    crops = state.get("crops", {})
    order = list(crops)
    order += [x["crop"] for x in state["tasks"] + state.get("milestones", []) if x["crop"] not in order]
    order = list(dict.fromkeys(order))
    label = lambda cid: crops.get(cid, {}).get("label", cid)

    def lines(task, head):
        out = ["- " + head]
        if task.get("also"):
            out.append("  También en: " + task["also"])
        dose = dose_text(task)
        if dose:
            out += ["  " + ("Dosis: " if isinstance(task["dose"], str) else "") + x for x in dose.split("\n")]
        if task.get("trigger"):
            out.append("  Cuándo: " + task["trigger"])
        return out

    before, late = [], set()  # not logged and already over: overdue, or ended before this half month
    for t in state["tasks"]:
        c = compute(t, state, today)
        if c["status"] == "overdue" or (c["status"] == "soon" and c["due_end"] < start):
            late.add((t["id"], c["due"]))
            before.append((c["due_end"], f"- {label(t['crop'])}: {t['name']} "
                                         f"({span(c['due'], c['due_end'])} {c['due_end'].year})"))

    body = [f"{start.day} AL {end.day} DE {MONTHS_LONG[start.month-1].upper()} DE {start.year}", ""]
    empty = True
    for cid in order:
        rows = []
        for t in state["tasks"]:
            if t["crop"] != cid:
                continue
            for s, e in pending_in(t, state, start, end, today):
                if (t["id"], s) not in late:
                    tag = " [según necesidad]" if t.get("optional") else ""
                    rows.append((max(s, start), 1, t["name"], lines(t, f"{span(s, e)}: {t['name']}{tag}")))
        for m in state.get("milestones", []):
            if m["crop"] != cid:
                continue
            for y in range(start.year - 1, end.year + 1):
                s, e = occurrence({"type": "window", "start": m["start"], "end": m["end"]}, y)
                if s <= end and e >= start:
                    rows.append((max(s, start), 0, m["name"], [f"* Hito, {span(s, e)}: {m['name']}"]))
        if rows:
            empty = False
            body.append(label(cid).upper())
            for *_, ls in sorted(rows):
                body += ls
            body.append("")
    if empty:
        body += ["Nada pendiente en este medio mes.", ""]

    if before:  # one line each and after the half month, so a long list does not hide it
        body += ["DE ANTES, SIN REGISTRAR COMO HECHAS", *(x for _, x in sorted(before)), ""]

    issues = [i for i in state.get("issues", []) if i.get("status") in ("open", "evaluate")]
    if issues:
        issues.sort(key=lambda i: (0 if i["status"] == "open" else 1, i.get("opened", "")))
        body.append("PROBLEMAS ABIERTOS")
        body += [f"- {i.get('title', '')}{'' if i['status'] == 'open' else ' (evaluar)'}" for i in issues]
        body.append("")
    body += ["Ver esta quincena: " + HALF_VIEW, "Programa completo: " + DASHBOARD, "Cuéntale a Claude qué hiciste para actualizar."]
    return {"start": start.isoformat(), "end": end.isoformat(),
            "subject": f"🌳 Huerto Lican Ray · {start.day} al {end.day} de {MONTHS_LONG[start.month-1]} de {start.year}",
            "body": "\n".join(body)}


def half_months(state, today):
    start, end = half_month(today)
    nxt = half_month(end + timedelta(days=1))
    # The next one is written as it will look on its first day
    return [half_month_email(state, start, end, today), half_month_email(state, *nxt, nxt[0])]


# ---------- Email HTML (inline styles: Gmail ignores <style> blocks) ----------
C = {"ink": "#16211B", "ink2": "#4A5650", "line": "#DCE1DC", "bg": "#FBFBF8", "plum": "#5A2346",
     "red": "#B3261E", "redbg": "#FCE8E6", "amber": "#8A4B00", "amberbar": "#D98A1C", "amberbg": "#FDEFD3",
     "green": "#22613A", "greenbar": "#3C8C57", "greenbg": "#E3F1E7", "neutral": "#4A5650", "neutralbg": "#ECEEEB"}
PILL = {"overdue": ("Vencida", "#FFFFFF", C["red"], C["red"]),
        "soon": ("Pronto", C["amber"], C["amberbg"], C["amberbar"]),
        "ok": ("Al día", C["green"], C["greenbg"], C["greenbar"]),
        "asneeded": ("Según necesidad", C["neutral"], C["neutralbg"], C["neutral"])}
FONT = "Archivo,Helvetica,Arial,sans-serif"
MONO = "'IBM Plex Mono',Menlo,Consolas,monospace"


def esc(x):
    return (str(x).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;"))


def card(title, status, lines):
    label, fg, bg, bar = PILL[status]
    expanded = []
    for t, col, extra in lines:
        for part in (t.split("\n") if t and not extra else [t]):
            expanded.append((part, col, extra))
    lines = expanded
    body = "".join(f'<div style="font-size:15px;line-height:1.4;color:{col};margin-top:5px;{extra}">{esc(t)}</div>'
                   for t, col, extra in lines if t)
    return (f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="border-collapse:separate;'
            f'margin:0 0 12px;background:#FFFFFF;border:1.5px solid {C["line"]};border-left:6px solid {bar};border-radius:12px">'
            f'<tr><td style="padding:12px 14px;font-family:{FONT};color:{C["ink"]}">'
            f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr>'
            f'<td style="font-size:18px;font-weight:700;line-height:1.25;font-family:{FONT};color:{C["ink"]}">{esc(title)}</td>'
            f'<td align="right" valign="top" style="white-space:nowrap;padding-left:8px">'
            f'<span style="display:inline-block;padding:4px 10px;border-radius:999px;font-size:13px;font-weight:700;'
            f'font-family:{FONT};color:{fg};background:{bg};border:1.5px solid {bar}">{label}</span></td></tr></table>'
            f'{body}</td></tr></table>')


def heading(t):
    return (f'<div style="font-family:{FONT};font-size:14px;font-weight:700;color:{C["ink2"]};'
            f'margin:22px 0 10px;text-transform:uppercase;letter-spacing:.04em">{esc(t)}</div>')


def email_html(d, today):
    h = [f'<div style="background:{C["bg"]};padding:20px 12px"><div style="max-width:560px;margin:0 auto">',
         f'<div style="font-family:{FONT};font-size:26px;font-weight:800;color:{C["ink"]}">Huerto '
         f'<span style="color:{C["plum"]}">Lican Ray</span></div>',
         f'<div style="font-family:{MONO};font-size:14px;color:{C["ink2"]};margin-top:4px">Resumen semanal · {fmt(today)}</div>']
    no, ns = len(d["overdue"]), sum(1 for x in d["due_next_30_days"] if x["status"] == "soon")
    def box(n, lbl, fg, bg, bd):
        return (f'<td width="50%" style="padding:0 4px"><div style="border:1.5px solid {bd};background:{bg};border-radius:12px;'
                f'padding:10px 12px"><div style="font-family:{MONO};font-size:26px;font-weight:600;color:{fg}">{n}</div>'
                f'<div style="font-family:{FONT};font-size:14px;color:{C["ink2"]}">{lbl}</div></div></td>')
    h.append('<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="margin:16px 0 0"><tr>'
             + box(no, "vencidas", C["red"] if no else C["ink"], C["redbg"] if no else "#FFFFFF", C["red"] if no else C["line"])
             + box(ns, "pronto (7 días)", C["amber"] if ns else C["ink"], C["amberbg"] if ns else "#FFFFFF", C["amberbar"] if ns else C["line"])
             + '</tr></table>')
    h.append(heading("Vencidas"))
    if d["overdue"]:
        for x in d["overdue"]:
            h.append(card(x["name"], "overdue", [(x["when"], C["red"], "font-family:" + MONO + ";font-weight:600"),
                                                 (x["dose"], C["ink"], ""), (("Cuándo: " + x["trigger"]) if x["trigger"] else None, C["ink2"], "")]))
    else:
        h.append(f'<div style="font-family:{FONT};font-size:15px;color:{C["ink2"]}">Nada vencido.</div>')
    if d["due_next_30_days"]:
        h.append(heading("Próximos 30 días"))
        for x in d["due_next_30_days"]:
            h.append(card(x["name"], x["status"], [(x["when"], C["ink"], "font-family:" + MONO),
                                                   (x["dose"], C["ink"], ""), (("Cuándo: " + x["trigger"]) if x["trigger"] else None, C["ink2"], "")]))
    if d["done_recently"]:
        h.append(heading("Hecho recientemente"))
        for x in d["done_recently"]:
            dd = date.fromisoformat(x["done"])
            extra = " · omitida" if x["skipped"] else ""
            note = f' · {esc(x["note"])}' if x["note"] else ""
            h.append(f'<div style="font-family:{FONT};font-size:15px;color:{C["ink"]};padding:8px 0;border-top:1px solid {C["line"]}">'
                     f'<span style="font-family:{MONO};color:{C["ink2"]}">{dd.day} {MONTHS[dd.month-1]}</span> · {esc(x["name"])}{extra}{note}</div>')
    if d["open_issues"]:
        h.append(heading("Problemas abiertos"))
        for i in d["open_issues"]:
            h.append(f'<div style="font-family:{FONT};font-size:15px;color:{C["ink"]};padding:8px 0;border-top:1px solid {C["line"]}">'
                     f'{"abierto" if i["status"] == "open" else "evaluar"} · {esc(i.get("title", ""))}</div>')
    if d["seasonal_note"]:
        h.append(f'<div style="font-family:{FONT};font-size:15px;color:{C["ink"]};background:#F3E9EF;border-radius:12px;'
                 f'padding:12px 14px;margin-top:18px">🌸 {esc(d["seasonal_note"])}</div>')
    h.append(f'<div style="margin:24px 0 8px"><a href="{d["dashboard"]}" style="display:inline-block;background:{C["plum"]};'
             f'color:#FFFFFF;text-decoration:none;font-family:{FONT};font-weight:700;font-size:16px;padding:13px 20px;'
             f'border-radius:12px">Abrir dashboard</a></div>')
    h.append(f'<div style="font-family:{FONT};font-size:14px;color:{C["ink2"]};margin-top:14px">Cuéntale a Claude qué cambió para actualizar.</div>')
    h.append('</div></div>')
    return "".join(h)


STATE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "state.json")


def load_state():
    if os.path.exists(STATE_FILE):
        with open(STATE_FILE, encoding="utf-8") as f:
            return json.load(f)
    state = fetch_state()  # one-time migration from the Gist
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)
        f.write("\n")
    print("state.json copied from the Gist")
    return state


def main():
    state = load_state()
    today = datetime.now(ZoneInfo(state["settings"]["timezone"])).date()  # real date, never assumed
    digest, alerts = build(state, today)
    digest["half_months"] = half_months(state, today)
    digest["email_html"] = email_html(digest, today)
    out = sys.argv[1] if len(sys.argv) > 1 else "."
    with open(os.path.join(out, "digest.json"), "w", encoding="utf-8") as f:
        json.dump(digest, f, ensure_ascii=False, indent=2)
    with open(os.path.join(out, "alerts.json"), "w", encoding="utf-8") as f:
        json.dump(alerts, f, ensure_ascii=False, indent=2)
    print(f"today={today} overdue={len(digest['overdue'])} next30={len(digest['due_next_30_days'])} alerts={len(alerts['items'])}")


if __name__ == "__main__":
    main()
