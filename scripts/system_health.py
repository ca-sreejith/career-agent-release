"""Private run reporting; a separate always-run workflow step sends this."""
import json
import os
from pathlib import Path
from scripts.preview_jobs import timestamp
from scripts.delivery_rules import delivery_done, fresh

PATH=Path("run-health.json")

def checkpoint(report):
    tmp=PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(report,sort_keys=True),encoding="utf-8")
    tmp.replace(PATH)

def snapshot(report,state,now):
    report["source_health"]={k:{"status":v.get("status"),"last_attempt":v.get("last_attempt"),
         "matches":v.get("matches"),"boards":v.get("boards",{})} for k,v in state.get("source_health",{}).items()}
    report["official"]={k:{f:v.get("health",{}).get(f) for f in
          ("status","last_attempt","scan_mode","pages","checked","pending","unresolved_details","outside_window","rejected","window_verified","expired_unchecked","early_career_search",
           "queue_pages_planned","queue_pages_checked","queued_recheck_candidates","queued_rechecked","queued_reverified","direct_queue_checked","direct_queue_reverified")}
          for k,v in state.get("official_progress",{}).items()}
    report["boards"]=state.get("board_discovery_status",{}).get("status",{})
    try:
        cfg=json.loads(Path("config/sources.json").read_text())
        report["big4_unapproved"]=[b["id"] for b in cfg.get("public_big4_employers",[]) if not (b.get("enabled") and b.get("approved_for_publishing"))]
    except (OSError,ValueError,KeyError):
        report["big4_unapproved"]=["unknown"]
    report["queued"]=len(state.get("vacancy_queue",{}))
    active=[j for j in state.get("vacancy_queue",{}).values() if fresh(j,now)]
    report["queue_public_pending"]=sum(not delivery_done(j,state.get("jobs",{})) for j in active)
    report["queue_private_only"]=sum(delivery_done(j,state.get("jobs",{})) and
         j.get("ca_required",False) and not delivery_done(j,state.get("private_ca_jobs",{})) for j in active)
    report["expired_unpublished"]=state.get("delivery_metrics",{}).get("expired_unpublished",0)
    report["uncertain_over_24h"]=sum(v.get("status")=="pending" and timestamp(v.get("at")) is not None and (now-timestamp(v["at"])).total_seconds()>=86400 for name in ("jobs","private_ca_jobs") for v in state.get(name,{}).values())
    report["uncertain"]=sum(v.get("status")=="pending" for name in ("jobs","private_ca_jobs") for v in state.get(name,{}).values())
    report["legacy_suppressed"]=sum(v.get("legacy_delivery_key") in state.get("jobs",{}) for m in state.get("official_progress",{}).values() for v in m.get("ids",{}).values())
    checkpoint(report)

def record(report,state,now):
    snapshot(report,state,now)
    history=state.setdefault("quality_run_history",[])
    warnings=[]
    for name,h in report.get("source_health",{}).items():
        previous=[r.get("source_health",{}).get(name,{}).get("matches") for r in history[-12:]
                  if r.get("status")!="skipped_no_sources_due" and r.get("source_health",{}).get(name,{}).get("last_attempt")==r.get("at")]
        if h.get("last_attempt")==report.get("at") and h.get("matches")==0 and sum(isinstance(n,int) and n>0 for n in previous)>=3:
            warnings.append(name+": zero matches after at least three nonzero runs")
    report["warnings"]=warnings
    checkpoint(report)
    history.append(dict(report))
    del history[:-180]

def format_report(r):
    q=r.get("quality",{})
    lines=["CAREER AGENT — SYSTEM HEALTH",
           "Run: "+str(r.get("at","unknown"))+" | "+r.get("status","failed before collection"),
           f"Normalized candidates: {q.get('collected','not measured')} | passed: {q.get('passed','not measured')}",
           f"Duplicates: {q.get('duplicates',0)} | quarantine: {q.get('quarantined','not measured')}",
           f"Published: {r.get('published','not measured')} | private CA: {r.get('private','not measured')} | delivery queue: {r.get('queued','unknown')}",
           f"Queue: {r.get('queue_public_pending','unknown')} awaiting public delivery | {r.get('queue_private_only','unknown')} private CA only",
           f"Uncertain delivery reservations: {r.get('uncertain','unknown')} | legacy IDs suppressed: {r.get('legacy_suppressed','unknown')}"]
    lines.append(f"Uncertain >24h: {r.get('uncertain_over_24h',0)} | expired without public delivery: {r.get('expired_unpublished',0)}")
    for firm,h in r.get("official",{}).items():
        lines.append(f"{firm}: {h.get('status')} | checked {h.get('checked')} | pending {h.get('pending')} | seven-day coverage certified: {h.get('window_verified') is True}")
        if h.get("direct_queue_checked"):
            lines.append(f"  Direct queue checks: {h.get('direct_queue_reverified',0)}/{h['direct_queue_checked']} reverified")
        if h.get("queue_pages_planned"):
            lines.append(f"  Queue recovery: {h.get('queue_pages_checked',0)}/{h['queue_pages_planned']} pages | {h.get('queued_reverified',0)} reverified of {h.get('queued_rechecked',0)} queue checks")
        if firm=="ey" and h.get("early_career_search"):
            early=h["early_career_search"]
            lines.append(f"  EY early careers (SAP): {early.get('keyword')} | {early.get('status')} | {early.get('verified',0)} verified; partial")
    for name,h in r.get("source_health",{}).items():
        if name not in {"official_careers","employer_expansion"}:
            lines.append(f"{name}: {h.get('status')} | {h.get('matches')} matches")
            for board,b in h.get("boards",{}).items():
                extra=f" | {b['advertised_open_jobs']} advertised / {b.get('matches',0)} verified samples" if b.get("advertised_open_jobs") is not None else ""
                if board=="crowe_india":
                    extra+=f" | {b.get('checked',0)} checked / {b.get('candidates',0)} recent India cards; seven-day coverage not certified"
                if board=="capgemini_india":
                    extra+=f" | sitemap: {b.get('checked',0)} checked / {b.get('candidates',0)} candidates; seven-day coverage not certified"
                if board=="barclays_india":
                    extra+=f" | finance category: {b.get('checked',0)} checked / {b.get('candidates',0)} cards / {b.get('matches',0)} matches; seven-day coverage not certified"
                if b.get("workday_links") is not None:
                    extra+=f" | Workday links {b['workday_links']}, checked {b.get('workday_checked',0)}, verified {b.get('matches',0)}"
                if b.get("workday_restriction"):
                    extra+=" | Workday restriction: "+str(b["workday_restriction"])
                lines.append(f"  {board}: {b.get('status')} {b.get('last_status') or ''}{extra}")
    for site,status in r.get("boards",{}).items():
        lines.append(f"{site}: {status}")
    lines.extend(r.get("warnings",[]))
    if r.get("big4_unapproved"):
        lines.append("Unapproved Big Four portals: "+", ".join(r["big4_unapproved"]))
    lines.extend(["EY Yello and PwC campus are not approved. EY SAP early searches are supplemental; Deloitte USI remains paused. Recovery checks are read-only; browser results do not certify coverage.",
        "Source results and observed IDs are not an independent market census. Unclassified or inaccessible listings are not counted as verified."])
    return "\n".join(lines)[:3500]

def expansion_report(boards):
    lines=["CAREER AGENT — EMPLOYER EXPANSION", "Pilot checks only until each source is explicitly approved. No coverage certification."]
    for name,b in sorted(boards.items()):
        reason=", ".join(f"{k} {v}" for k,v in sorted(b.get("outcomes",{}).items()))
        lines.append(f"{name}: {b.get('status','unknown')} | {b.get('checked',0)}/{b.get('candidates',0)} checked | {b.get('matches',0)} verified samples | {b.get('approval','pilot_only')}")
        if reason:
            lines.append("  "+reason)
    return "\n".join(lines)[:3500]


def main():
    from scripts.publish_jobs import telegram
    admin=os.environ.get("TELEGRAM_ADMIN_CHAT_ID","")
    if not admin.isdecimal() or admin==os.environ.get("TELEGRAM_CHAT_ID"):
        raise RuntimeError("Private health destination invalid")
    r=json.loads(PATH.read_text()) if PATH.exists() else {}
    if r.get("status")=="running":
        r["status"]="failed or interrupted (last checkpoint)"
    telegram(admin,format_report(r))
    expansion=r.get("source_health",{}).get("employer_expansion",{})
    if expansion.get("last_attempt")==r.get("at") and expansion.get("boards"):
        telegram(admin,expansion_report(expansion["boards"]))

if __name__=="__main__":
    main()
