"""Builds the client-facing HTML report from the audit results. Standard library only."""
import csv
import html
import os
from collections import Counter
from decimal import Decimal

HERE = os.path.dirname(os.path.abspath(__file__))
SEVERITY_ORDER = ["Critical", "High", "Medium", "Low", "Info"]
SYMBOL = {"GBP": "£", "EUR": "€"}
CLIENT = "Harrow & Finch Distribution Ltd"
TARGET = "Business Central-style cloud ERP"
LEGACY = "legacy desktop accounts package"


def esc(v):
    return html.escape("" if v is None else str(v))


def money(v, cur):
    sym = SYMBOL.get(cur, cur + " ")
    v = Decimal(v)
    return f"{'-' if v < 0 else ''}{sym}{abs(v):,.2f}"


def pct(a, b):
    return 100.0 * float(a) / float(b) if b else 0.0


def rag(p):
    return "green" if p >= 95 else "amber" if p >= 80 else "red"


def sev(s):
    return f'<span class="sev sev-{s.lower()}">{esc(s)}</span>'


def hours(minutes):
    h = minutes / 60
    return f"{h:.1f} h" if h < 10 else f"{h:.0f} h"


def read_mapping(name):
    with open(os.path.join(HERE, "mapping", name), newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def by_severity(checks):
    return sorted(checks, key=lambda c: (SEVERITY_ORDER.index(c["severity"]), -c["count"]))


def examples_for(findings, check_id, n=4):
    rows = [f for f in findings if f["check"]["id"] == check_id][:n]
    return "".join(
        f"<li><code>{esc(f['ref'])}</code> {'' if f['value'] == f['ref'] else esc(f['value'][:80])}"
        f"{' <span class=muted>' + esc(f['detail']) + '</span>' if f['detail'] else ''}</li>"
        for f in rows)


def check_table(checks, findings, actions, extra_rows=""):
    rows = []
    for c in by_severity([c for c in checks if c["action"] in actions and c["count"]]):
        rows.append(
            f"<tr><td class=id>{esc(c['id'])}</td><td>{sev(c['severity'])}</td>"
            f"<td><strong>{esc(c['title'])}</strong><ul class=ex>{examples_for(findings, c['id'])}</ul></td>"
            f"<td class=num>{c['count']}</td><td>{esc(c['resolution'])}</td><td>{esc(c['owner'])}</td></tr>")
    if not rows and not extra_rows:
        return "<p class=muted>None found.</p>"
    return ("<table class=findings><thead><tr><th>Check</th><th>Severity</th><th>Issue and examples</th>"
            "<th class=num>Records</th><th>What happens next</th><th>Owner</th></tr></thead><tbody>"
            + "".join(rows) + extra_rows + "</tbody></table>")


def profile_table(prof):
    body = "".join(
        f"<tr><td><code>{esc(p['field'])}</code></td><td class=num>{p['fill_pct']:.0f}%</td>"
        f"<td class=num>{p['distinct']}</td><td class=num>{p['max_len']}</td><td class=muted>{esc(p['examples'][:90])}</td></tr>"
        for p in prof)
    return ("<table><thead><tr><th>Field</th><th class=num>Filled</th><th class=num>Distinct</th>"
            "<th class=num>Max length</th><th>Most common values</th></tr></thead><tbody>" + body + "</tbody></table>")


def mapping_table(rows):
    has_len = any(r.get("max_length") for r in rows)
    body = "".join(
        f"<tr><td><code>{esc(r['legacy_field'])}</code></td><td>{esc(r['target_field'])}</td>"
        + (f"<td class=num>{esc(r.get('max_length', ''))}</td>" if has_len else "")
        + f"<td>{esc(r['rule'])}</td></tr>" for r in rows)
    return ("<table><thead><tr><th>Legacy field</th><th>Target field</th>"
            + ("<th class=num>Max length</th>" if has_len else "") + "<th>Rule</th></tr></thead><tbody>" + body + "</tbody></table>")


def bar(segments):
    segments = [s for s in segments if s[1]]
    total = sum(n for _, n, _ in segments) or 1
    parts = "".join(f'<span class="seg {cls}" style="width:{100 * n / total:.2f}%" title="{esc(label)}: {n}"></span>'
                    for label, n, cls in segments)
    legend = "".join(f'<span class=key><i class="{cls}"></i>{esc(label)} <strong>{n}</strong></span>'
                     for label, n, cls in segments)
    return f'<div class=bar>{parts}</div><div class=legend>{legend}</div>'


def rec_sentence(r):
    c = r["currency"]
    if r["difference"] == 0:
        return f"<strong>{c}: agrees</strong> to the aged debtors report ({money(r['control'], c)})."
    direction = "lower" if r["difference"] < 0 else "higher"
    return (f"<strong>{c}: {money(abs(r['difference']), c)} unexplained.</strong> The extract is {direction} than the "
            f"aged debtors report ({money(r['comparable'], c)} against {money(r['control'], c)}).")


def write(path, s):
    checks, findings = s["checks"], s["findings"]
    cust, items, recs = s["customers"], s["items"], s["recs"]
    cnt = {c["id"]: c["count"] for c in checks}
    cs = Counter(r["_status"] for r in cust)
    its = Counter(r["_status"] for r in items)
    effort = {r["check"]: (int(r["minutes_per_record"]), r["basis"]) for r in read_mapping("effort_assumptions.csv")}

    c_total, i_total = len(cust), len(items)
    c_copies, c_dormant = cnt.get("C01", 0), cnt.get("C25", 0)
    c_scope = c_total - cs["excluded"]
    c_ready = cs["ready"] + cs["fixed"]
    c_pct = pct(c_ready, c_scope)
    i_scope = i_total - its["excluded"]
    i_ready = its["ready"] + its["fixed"]
    value_pcts = {r["currency"]: pct(r["ready"], r["ready"] + r["held"]) for r in recs}
    worst = min([c_pct] + list(value_pcts.values()))
    reconciled = all(r["difference"] == 0 for r in recs)
    accounted = all(r["unaccounted"] == 0 and r["n_unreadable"] == 0 for r in recs)
    overall = rag(worst)
    if overall == "green" and not reconciled:
        overall = "amber"
    overall_word = {"green": "Ready to load", "amber": "Nearly ready: decisions needed",
                    "red": "Not ready: significant clean-up needed"}[overall]

    blocks = by_severity([c for c in checks if c["action"] == "block" and c["count"]])
    cust_blocks = [c for c in blocks if c["table"] == "customers"]
    total_minutes = sum(c["count"] * effort.get(c["id"], (5, ""))[0] for c in blocks)
    n_warn_records = len({(f["table"], f["row"]) for f in findings if f["check"]["action"] == "warn"})
    gbp = next((r for r in recs if r["currency"] == "GBP"), None)
    biggest = max(cust_blocks, key=lambda c: c["count"]) if cust_blocks else None

    # ---- summary messages
    messages = [
        f"<strong>{c_scope}</strong> of {c_total} customer rows are in scope, after removing {c_copies} rows the extract "
        f"exported twice and {c_dormant} dormant closed accounts that belong in the archive.",
        f"<strong>{c_pct:.0f}%</strong> of in-scope customers can load now; {cs['fixed']} of them needed automatic "
        f"corrections first. All {s['n_tlog']} corrections are logged field by field.",
    ]
    if biggest:
        messages.append(
            f"<strong>{cs['blocked']} customers</strong> need a decision from your team before they can load. The "
            f"largest group is <em>{esc(biggest['title'].lower())}</em> ({biggest['count']} records).")
    if gbp:
        messages.append(
            f"<strong>{money(gbp['held'], 'GBP')}</strong> of GBP open items ({100 - value_pcts['GBP']:.0f}% of the "
            f"balance) is held. {its['held_dep']} of the {its['blocked'] + its['held_dep']} held items have nothing "
            f"wrong with them: they are waiting for their customer to be decided.")
    messages.append("Reconciliation to the aged debtors report: " + " ".join(rec_sentence(r) for r in recs))

    kpis = [
        ("Customers in scope", f"{c_scope}", f"of {c_total} rows extracted"),
        ("Customers ready to load", f"{c_pct:.0f}%", f"{c_ready} ready, {cs['blocked']} held"),
        ("Open items ready", f"{pct(i_ready, i_scope):.0f}%", f"{i_ready} of {i_scope} items"),
    ] + [(f"{r['currency']} balance ready", f"{value_pcts[r['currency']]:.0f}%",
          f"{money(r['ready'], r['currency'])} of {money(r['ready'] + r['held'], r['currency'])}") for r in recs] + [
        ("Client effort to clear", hours(total_minutes), "planning estimate, see section 2")]
    kpi_html = "".join(f"<div class=kpi><div class=kl>{esc(a)}</div><div class=kv>{esc(b)}</div>"
                       f"<div class=ks>{esc(c)}</div></div>" for a, b, c in kpis)

    cust_bar = bar([("Ready", cs["ready"], "s-ready"), ("Ready after automatic fixes", cs["fixed"], "s-fixed"),
                    ("Held for a decision", cs["blocked"], "s-held"), ("Excluded", cs["excluded"], "s-excl")])
    item_bar = bar([("Ready", its["ready"], "s-ready"), ("Ready after automatic fixes", its["fixed"], "s-fixed"),
                    ("Held for a decision", its["blocked"], "s-held"),
                    ("Waiting on a held customer", its["held_dep"], "s-dep"), ("Excluded", its["excluded"], "s-excl")])

    # ---- decision list with effort
    decision_rows = "".join(
        f"<tr><td class=id>{esc(c['id'])}</td><td>{sev(c['severity'])}</td><td>{esc(c['title'])}</td>"
        f"<td class=num>{c['count']}</td><td>{esc(c['owner'])}</td>"
        f"<td class=num>{effort.get(c['id'], (5, ''))[0]} min</td>"
        f"<td class=num>{hours(c['count'] * effort.get(c['id'], (5, ''))[0])}</td></tr>" for c in blocks)
    decision_table = (
        "<table><thead><tr><th>Check</th><th>Severity</th><th>Decision needed</th><th class=num>Records</th>"
        "<th>Owner</th><th class=num>Per record</th><th class=num>Effort</th></tr></thead><tbody>" + decision_rows
        + f"<tr class=total><td colspan=3>Total for your team</td><td class=num>{sum(c['count'] for c in blocks)}</td>"
          f"<td></td><td></td><td class=num>{hours(total_minutes)}</td></tr></tbody></table>")

    # ---- risks
    risks = []
    if gbp and gbp["held"]:
        risks.append(
            f"<strong>Opening balance.</strong> Until the held customers are decided, {money(gbp['held'], 'GBP')} "
            f"of receivables cannot load, and the debtors balance in the new system will not match the old one.")
    if cnt.get("C04"):
        risks.append(
            f"<strong>Duplicate accounts.</strong> If the {cnt['C04']} probable duplicates load as they are, the same "
            f"customer is chased and credit-checked on two accounts, and merging after go-live is harder than deciding now.")
    for r in recs:
        if r["difference"] != 0:
            risks.append(
                f"<strong>Reconciliation.</strong> {money(abs(r['difference']), r['currency'])} in {r['currency']} is "
                f"unexplained. Finance cannot sign off the opening balance until it is traced. The usual cause is "
                f"cash or a credit posted between the report and the extract, so the first step is a list of postings "
                f"dated after cut-off.")
    risks.append(
        f"<strong>Timing.</strong> The data work is done in minutes once decisions exist; the decisions are the critical "
        f"path. About {hours(total_minutes)} of your team's time, mostly credit control, should be booked before the "
        f"trial load.")

    dep_row = (f"<tr><td class=id>DEP</td><td>{sev('High')}</td><td><strong>Open items waiting on a held customer"
               f"</strong><div class=muted>No issue of their own; they load once the customer is decided.</div></td>"
               f"<td class=num>{its['held_dep']}</td><td>Clears with the customer decision</td>"
               f"<td>Credit control</td></tr>") if its["held_dep"] else ""

    rec_rows = ""
    for r in recs:
        c = r["currency"]
        ok = r["difference"] == 0
        rec_rows += (
            f"<tr><th colspan=3 class=cur>{esc(c)}</th></tr>"
            f"<tr><td>Open items extract, as received</td><td class=num>{money(r['extract'], c)}</td><td></td></tr>"
            f"<tr><td>Less rows duplicated by the extract ({r['n_copies']})</td><td class=num>{money(-r['copies'], c)}</td><td></td></tr>"
            f"<tr><td>Less documents dated after cut-off ({r['n_late']})</td><td class=num>{money(-r['late'], c)}</td><td></td></tr>"
            f"<tr class=sub><td>Extract at cut-off</td><td class=num>{money(r['comparable'], c)}</td><td></td></tr>"
            f"<tr><td>Aged debtors report at cut-off (control total)</td><td class=num>{money(r['control'], c)}</td><td></td></tr>"
            f"<tr class='tot {'ok' if ok else 'bad'}'><td>Difference to explain</td><td class=num>{money(r['difference'], c)}</td>"
            f"<td>{'Agrees' if ok else 'Investigate'}</td></tr>"
            f"<tr><td class=indent>Of the extract at cut-off: ready to load ({r['n_ready']} items)</td><td class=num>{money(r['ready'], c)}</td><td></td></tr>"
            f"<tr><td class=indent>Held for a decision ({r['n_held']} items)</td><td class=num>{money(r['held'], c)}</td><td></td></tr>"
            f"<tr><td class=indent>Fully paid items left out ({r['n_paid']})</td><td class=num>{money(r['paid'], c)}</td><td></td></tr>"
            f"<tr><td class=indent>Not accounted for</td><td class=num>{money(r['unaccounted'], c)}</td>"
            f"<td class=muted>{'every item has a status' if r['unaccounted'] == 0 else 'check'}</td></tr>")

    enc = ", ".join(f"<code>{esc(k)}</code> read as {esc(v)}" for k, v in s["encodings"].items())
    cutoff = s["cutoff"].strftime("%d %B %Y").lstrip("0")
    effort_rows = "".join(
        f"<tr><td class=id>{esc(c['id'])}</td><td>{esc(c['title'])}</td><td class=num>{effort.get(c['id'], (5, ''))[0]} min</td>"
        f"<td>{esc(effort.get(c['id'], (5, 'Default allowance'))[1])}</td></tr>" for c in blocks)

    doc = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="author" content="Jude Omidiran">
<title>Data quality audit: customers and open receivables (sample)</title>
<style>
:root {{ --ink:#1d2433; --muted:#5d6678; --line:#e3e6ec; --soft:#f6f7f9; --accent:#1f5f8b;
        --ready:#2e8b57; --fixed:#7fb88f; --held:#d9822b; --dep:#f0c08a; --excl:#b8bec9; }}
* {{ box-sizing:border-box; }}
body {{ margin:0; font:15px/1.55 -apple-system, "Segoe UI", Roboto, Helvetica, Arial, sans-serif; color:var(--ink); background:#fff; }}
main {{ max-width:1040px; margin:0 auto; padding:40px 28px 80px; }}
header.cover {{ border-bottom:3px solid var(--accent); padding-bottom:20px; margin-bottom:8px; }}
.eyebrow {{ text-transform:uppercase; letter-spacing:.08em; font-size:12px; color:var(--accent); font-weight:600; }}
h1 {{ font-size:30px; line-height:1.2; margin:6px 0 10px; }}
h2 {{ font-size:21px; margin:40px 0 12px; padding-top:8px; border-top:1px solid var(--line); }}
h3 {{ font-size:16px; margin:26px 0 8px; }}
.part {{ margin-top:56px; padding:10px 14px; background:var(--accent); color:#fff; border-radius:6px; font-weight:600; letter-spacing:.02em; }}
.meta {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(200px,1fr)); gap:4px 24px; color:var(--muted); font-size:14px; }}
.meta b {{ color:var(--ink); font-weight:600; }}
.notice {{ background:#fff8e6; border:1px solid #f1dca4; padding:10px 14px; border-radius:6px; font-size:13.5px; margin:18px 0 0; }}
.verdict {{ display:flex; align-items:center; gap:14px; margin:22px 0 8px; padding:14px 18px; border-radius:8px; background:var(--soft); }}
.dot {{ width:16px; height:16px; border-radius:50%; flex:none; }}
.dot.green {{ background:var(--ready); }} .dot.amber {{ background:var(--held); }} .dot.red {{ background:#c0392b; }}
.verdict strong {{ font-size:18px; }}
.kpis {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(150px,1fr)); gap:12px; margin:16px 0 6px; }}
.kpi {{ border:1px solid var(--line); border-radius:8px; padding:12px 14px; }}
.kl {{ font-size:12.5px; color:var(--muted); }} .kv {{ font-size:25px; font-weight:650; margin:2px 0; }}
.ks {{ font-size:12.5px; color:var(--muted); }}
ul.msgs li {{ margin:6px 0; }}
.bar {{ display:flex; height:22px; border-radius:5px; overflow:hidden; background:var(--soft); margin:8px 0 6px; }}
.seg {{ display:block; height:100%; }}
.s-ready {{ background:var(--ready); }} .s-fixed {{ background:var(--fixed); }} .s-held {{ background:var(--held); }}
.s-dep {{ background:var(--dep); }} .s-excl {{ background:var(--excl); }}
.legend {{ display:flex; flex-wrap:wrap; gap:6px 18px; font-size:13px; color:var(--muted); }}
.legend i {{ display:inline-block; width:10px; height:10px; border-radius:2px; margin-right:6px; vertical-align:-1px; }}
table {{ width:100%; border-collapse:collapse; font-size:13.5px; margin:8px 0 4px; }}
th, td {{ overflow-wrap:anywhere; text-align:left; vertical-align:top; padding:7px 9px; border-bottom:1px solid var(--line); }}
thead th {{ background:var(--soft); font-weight:600; font-size:12.5px; color:var(--muted); }}
td.num, th.num {{ text-align:right; white-space:nowrap; font-variant-numeric:tabular-nums; }}
td.id {{ font-family:ui-monospace, Menlo, monospace; font-size:12.5px; color:var(--muted); white-space:nowrap; }}
tr.total td {{ font-weight:700; border-top:2px solid var(--ink); }}
code {{ font-family:ui-monospace, Menlo, monospace; font-size:12.5px; background:var(--soft); padding:1px 4px; border-radius:3px; }}
.muted {{ color:var(--muted); }}
ul.ex {{ margin:4px 0 0; padding-left:16px; font-size:12.5px; }}
ul.ex li {{ margin:1px 0; }}
.sev {{ display:inline-block; font-size:11.5px; font-weight:600; padding:1px 8px; border-radius:10px; white-space:nowrap; }}
.sev-critical {{ background:#fde2e0; color:#a12318; }} .sev-high {{ background:#feead2; color:#9a4a07; }}
.sev-medium {{ background:#fdf3c4; color:#7a5a00; }} .sev-low {{ background:#e1edfb; color:#1d4f91; }}
.sev-info {{ background:#eceef2; color:#4a5263; }}
table.rec {{ max-width:760px; }}
table.rec th.cur {{ background:var(--soft); font-size:13px; color:var(--ink); }}
table.rec tr.sub td {{ font-weight:600; }}
table.rec td.indent {{ padding-left:26px; color:var(--muted); }}
table.rec tr.tot td {{ font-weight:700; border-top:2px solid var(--ink); border-bottom:2px solid var(--ink); }}
table.rec tr.tot.ok td:last-child {{ color:var(--ready); }} table.rec tr.tot.bad td:last-child {{ color:#c0392b; }}
ol.steps li, ul.risks li {{ margin:8px 0; }}
.two {{ display:grid; grid-template-columns:1fr 1fr; gap:24px; }}
@media (max-width:760px) {{ .two {{ grid-template-columns:1fr; }} main {{ padding:24px 16px 60px; }} }}
footer {{ margin-top:48px; padding-top:14px; border-top:1px solid var(--line); font-size:12.5px; color:var(--muted); }}
@media print {{
  body {{ font-size:11.5px; -webkit-print-color-adjust:exact; print-color-adjust:exact; }}
  main {{ padding:0; max-width:none; }} h2 {{ margin-top:22px; }} .part {{ break-before:page; margin-top:0; }}
  tr, .kpis, .verdict {{ break-inside:avoid; }}
}}
</style></head>
<body><main>

<header class="cover">
  <div class="eyebrow">Data quality audit · pre-migration</div>
  <h1>Customer master and open receivables:<br>readiness for migration</h1>
  <div class="meta">
    <div>Client <b>{esc(CLIENT)}</b></div>
    <div>From <b>{esc(LEGACY)}</b></div>
    <div>To <b>{esc(TARGET)}</b></div>
    <div>Cut-off <b>{cutoff}</b></div>
    <div>Prepared by <b>Jude Omidiran</b></div>
  </div>
  <p class="notice"><strong>Sample deliverable.</strong> The client, its customers and every record in this report are
  fictional, generated by <code>generate_sample_data.py</code> with typical legacy problems seeded in. The audit itself
  is real: it reads the files, runs the checks and writes this report, and can be re-run on any extract with the same layout.</p>
</header>

<h2>1. Summary</h2>
<div class="verdict"><span class="dot {overall}"></span><div><strong>{overall_word}</strong>
<div class="muted">Readiness is the lower of the customer score and the open-balance score: green from 95%, amber from 80%.
Never green while the reconciliation has an unexplained difference.</div></div></div>
<div class="kpis">{kpi_html}</div>
<ul class="msgs">{''.join(f'<li>{m}</li>' for m in messages)}</ul>
<h3>Customers</h3>{cust_bar}
<h3>Open items</h3>{item_bar}

<h2>2. Decisions your team needs to make before load</h2>
<p>These records are held out of the load files. Each line of <code>exceptions.csv</code> names the record, the issue,
a suggested resolution and an owner. Effort is a planning estimate from the per-record allowances in appendix C; agree
them with the people who will do the work.</p>
{decision_table}

<h2>3. Risks to go-live if nothing is done</h2>
<ul class="risks">{''.join(f'<li>{r}</li>' for r in risks)}</ul>

<h2>4. Recommended next steps</h2>
<ol class="steps">
<li><strong>Work through the decision list</strong>, starting with duplicate customers and closed accounts with
balances: their open items are held until they are decided.</li>
<li><strong>Trace the reconciliation difference</strong> and agree the aged debtors total to the debtors control
account in the trial balance, so finance can sign off the opening balance.</li>
<li><strong>Sign off the exclusions:</strong> the {c_dormant} dormant closed accounts, fully paid items, and documents
dated after cut-off.</li>
<li><strong>Close the mapping gaps</strong> (payment terms with no target code, unrecognised countries) by editing
<code>mapping/*.csv</code>; the next run picks the changes up.</li>
<li><strong>Trial load</strong> into a test company, re-run the audit on a fresh extract, and compare counts and balances.</li>
<li><strong>Final run at cut-off:</strong> fresh extract, final audit, reconciliation signed, then load to live.</li>
</ol>

<div class="part">Detail for the project team</div>

<h2>5. What was checked and how</h2>
<div class="two"><div>
<p><strong>Received:</strong> <code>customers.csv</code> ({c_total} rows, {len(s['cust_profile'])} fields),
<code>open_items.csv</code> ({i_total} rows) and the aged debtors summary at cut-off as the control total.
Encoding: {enc}.</p>
<ol class="steps">
<li>Profile every field: fill rate, distinct values, lengths, common values (appendix A).</li>
<li>Run {len(checks)} rule checks written in SQL: duplicates, mandatory fields, formats, field lengths, code
mappings, links between customers and open items, and business rules such as dormancy and credit limits.</li>
<li>Give every record one status: ready, ready after automatic fixes, held for a decision, or excluded.</li>
<li>Apply the agreed fixes, build load files, and log every change.</li>
<li>Reconcile open balances to the aged debtors report, by currency.</li>
</ol></div><div>
<p><strong>Delivered with this report:</strong></p>
<ul>
<li><code>exceptions.csv</code>: {s['n_exceptions']} lines, one per record and issue. Filter on <em>Action</em> for the decision list.</li>
<li><code>load_ready/customers_load.csv</code> ({s['n_cust_load']} customers) and <code>open_entries_load.csv</code> ({s['n_item_load']} items).</li>
<li><code>transformation_log.csv</code>: {s['n_tlog']} field changes, before and after.</li>
<li>The check scripts, so the same audit runs again on the final extract.</li>
</ul>
<p><strong>Severity:</strong> {sev('Critical')} would break the load or the balances ·
{sev('High')} would load wrong data that matters · {sev('Medium')} needs attention but does not stop go-live ·
{sev('Low')} {sev('Info')} housekeeping and automatic fixes.</p>
</div></div>

<h2>6. Held records, with examples</h2>
<h3>Customers</h3>
{check_table([c for c in checks if c['table'] == 'customers'], findings, {'block'})}
<h3>Open items</h3>
{check_table([c for c in checks if c['table'] == 'items'], findings, {'block'}, extra_rows=dep_row)}

<h2>7. Fixed automatically, excluded, and clean-up after go-live</h2>
<h3>Automatic fixes (applied in the load files)</h3>
{check_table(checks, findings, {'fix'})}
<h3>Excluded from the load</h3>
{check_table(checks, findings, {'exclude'})}
<h3>Loads now, tidy up after go-live ({n_warn_records} records)</h3>
<p class="muted">These do not stop the migration but cause friction later: bounced invoice e-mails, VAT numbers missing from invoices, old debt carried forward.</p>
{check_table(checks, findings, {'warn'})}

<h2>8. Reconciliation of open receivables</h2>
<p>Two tests. First, the extract at cut-off should equal the aged debtors report. Second, every item in it must be
either loaded, held or left out as fully paid, so nothing is lost between the old system and the new one.
{'Both pass.' if reconciled and accounted else 'A difference in the first test means something was posted between the report and the extract, or the two were run with different settings.'}</p>
<table class="rec"><tbody>{rec_rows}</tbody></table>

<h2>Appendix A. Field profile</h2>
<h3>customers.csv</h3>{profile_table(s['cust_profile'])}
<h3>open_items.csv</h3>{profile_table(s['item_profile'])}

<h2>Appendix B. Field mapping and transformation rules</h2>
<h3>Customers</h3>{mapping_table(read_mapping('customer_mapping.csv'))}
<h3>Open items (opening balance entries)</h3>{mapping_table(read_mapping('open_entries_mapping.csv'))}

<h2>Appendix C. Effort allowances</h2>
<table><thead><tr><th>Check</th><th>Decision</th><th class=num>Per record</th><th>Basis</th></tr></thead><tbody>{effort_rows}</tbody></table>

<footer>Sample data quality audit by Jude Omidiran. Generated by <code>run_audit.py</code> from the files in
<code>data/legacy/</code>. All company names, addresses, phone numbers and amounts are fictional.</footer>
</main></body></html>
"""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(doc)
