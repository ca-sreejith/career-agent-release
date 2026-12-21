"""Seven-day official employer collection; never equate index coverage with
eligible/detail coverage. Date-less EY indexes have a best-effort frontier,
not an assumed date cutoff. Production delivery still requires live membership.
"""
import datetime as dt
import re
from collections import Counter
from urllib.parse import urlsplit, parse_qs, urlencode
from scripts import official_careers as oc
from scripts.delivery_rules import IST, fresh
from scripts.nationwide_audit import PageMetadata, raw_rows
from scripts.structured_jobs import extract, extract_microdata, canonical_url, locations
from scripts.preview_jobs import timestamp

FINAL = {"verified", "not_verified_or_ineligible"}
EARLY_TITLE = re.compile(r"\b(?:interns?|internship|articleship|article assistant|industrial train(?:ee|ing)|trainee|graduate|campus|fresher)\b", re.I)

def early_indexes(board):
    """Stable IDs for supplementary nationwide searches on the approved EY host."""
    if board.get("id") != "ey":
        return []
    p = urlsplit(board["index"])
    q = parse_qs(p.query, keep_blank_values=True)
    result = []
    for term in board.get("early_career_keywords", []):
        if not re.fullmatch(r"[a-z ]{2,40}", term):
            continue
        result.append((term, p._replace(query=urlencode(dict(q, q=[term]), doseq=True)).geturl()))
    return result

def detail_evidence(row, markup, firm, now):
    """Assess date evidence even when qualification/expiry gates reject a role.
    A layout mismatch is unresolved, never counted as an ineligible job.
    """
    name,host,_=oc.OFFICIAL[firm]
    page=canonical_url(row.get("url",""),{host})
    if not page or not oc.detail_id(page,firm):
        return None, "unresolved", None
    nodes=extract(markup) or extract_microdata(markup,page,name,row.get("location",""))
    matched=[]
    for node in nodes:
        org=node.get("hiringOrganization")
        title=" ".join(str(node.get("title","")).casefold().split())
        link=canonical_url(str(node.get("url") or page),{host})
        if (not isinstance(org,dict) or name.casefold() not in str(org.get("name","")).casefold()
                or title!=" ".join(row["title"].casefold().split())
                or link.rstrip("/")!=page.rstrip("/")):
            continue
        raw=node.get("datePosted")
        if timestamp(raw):
            matched.append((node,str(raw)))
    if len(matched)!=1:
        return None,"unresolved",None
    node,raw=matched[0]
    parsed=timestamp(raw)
    iso=parsed.date().isoformat()
    if not fresh({"posted_at":raw},now):
        # Future dates are anomalies, not known historical vacancies.
        if parsed.date() > now.astimezone(IST).date() or parsed > now and "T" in raw:
            return None,"unresolved",None
        return None,"outside_window",raw
    if row.get("date") and row["date"] != iso:
        return None,"unresolved",raw
    job=oc.valid_detail(row,markup,firm,now)
    if job:
        return job,"verified",raw
    # Explicit date, matched identity, Indian geography and nonempty employer
    # description allow the production eligibility gate to decide. Missing
    # country/description/schema stays unresolved rather than inflating coverage.
    if locations(node) and str(node.get("description") or "").strip():
        return None,"not_verified_or_ineligible",raw
    return None,"unresolved",raw

def observed_page(markup, url, firm, number):
    m=PageMetadata()
    m.feed(markup)
    counts=m.counts()
    raw=raw_rows(markup,url,firm)
    good=bool(counts and raw and counts[3]==number+1 and counts[0]==number*25+1 and counts[1]-counts[0]+1==len(raw))
    return raw,counts,good


def queue_page_targets(history, queued_keys, memory, available_indexes, limit):
    """Revisit pages containing undelivered IDs, rotating fairly across pages.

    Stored membership is only a hint for where to look. A fresh index and
    fresh detail must still agree before a job is returned.
    """
    counts=Counter((v.get("index",0),v.get("page",0)) for v in history.values()
                   if v.get("delivery_key") in queued_keys and
                   v.get("index",0) in available_indexes and
                   isinstance(v.get("page",0),int) and v.get("page",0)>=0)
    attempts=memory.setdefault("queue_page_attempts",{})
    active={f"{i}:{n}" for i,n in counts}
    for key in list(attempts):
        if key not in active:
            del attempts[key]
    # Oldest attempt first (including never attempted); densest pages break
    # ties, so a large backlog does not strand jobs on low-volume pages.
    return sorted(counts,key=lambda k:(attempts.get(f"{k[0]}:{k[1]}",""),-counts[k],k))[:limit]


def drain_order(pending, queued, repeats, cap, enabled):
    if not enabled:
        order=list(pending)
        for j,key in enumerate(queued[:12]+repeats[:4]):
            order.insert(3+j*4,key)
        return order
    # Prefer three delivery rechecks for each new detail while the queue is
    # nonempty; still reserve time for fresh discovery. The existing global
    # detail cap, per-host crawl delay and time budget are unchanged.
    order=[]
    remaining=list(pending)
    backlog=list(queued)
    while backlog or remaining:
        order.extend(backlog[:3])
        del backlog[:3]
        if remaining:
            order.append(remaining.pop(0))
        if len(order)>=cap:
            break
    return list(dict.fromkeys(order+backlog+remaining+repeats[:4]))


def scan_recent(board,now,memory,report,read,queued_keys=()):
    firm=board["id"]
    name,_,_=oc.OFFICIAL[firm]
    today=now.astimezone(IST).date()
    cutoff=(today-dt.timedelta(days=7)).isoformat()
    old=memory.get("ids",{})
    if not memory.get("recent_v1"):
        # A legacy checked flag could mean a parser failure. Re-evaluate it
        # once under the stronger date/detail outcome accounting.
        for entry in old.values():
            for field in ("checked","result","retry_after","attempts"):
                entry.pop(field,None)
        memory["recent_v1"]=True
    # Only still-recent dates or recently observed unknown dates survive.
    history={k:v for k,v in old.items() if v.get("seen","")>=cutoff and
             (not v.get("date") or v["date"]>=cutoff)}
    if not memory.get("identity_v2"):
        for entry in history.values():
            if entry.get("result")=="verified":
                entry["legacy_delivery_key"]=entry.pop("delivery_key",None)
                entry.pop("checked",None)
                entry.pop("result",None)
        memory["identity_v2"]=True
    report["expired_unchecked"]=sum(not v.get("checked") for k,v in old.items() if k not in history)
    memory["ids"]=history
    stale=memory.setdefault("recent_stale",{})
    for key in list(stale):
        if stale[key].get("seen","") < cutoff:
            del stale[key]
    current={}
    raw_current={}
    page_ids={}
    diagnostics=[]
    early_ids=set()
    report["stage"]="index"

    def visit(i,number,index):
        target=oc.page_url(index,firm,number)
        markup,actual=read(target,index=True)
        report["pages"]+=1
        raw,counts,good=observed_page(markup,actual,firm,number)
        rows=oc.index_rows(markup,actual,name,today,qualification_first=True,national_scope=True)
        indexes=page_ids.setdefault((i,number),set())
        for key,(location,date) in raw.items():
            raw_current[key]=date
        for row in rows:
            key=oc.detail_id(row["url"],firm)
            if not key or firm=="deloitte" and not row.get("date"):
                continue
            indexes.add(key)
            if firm=="ey" and i>0 and EARLY_TITLE.search(row["title"]):
                early_ids.add(key)
            if key in current:
                continue
            # Old dates are remembered for deduplication, never queued. A new
            # head appearance after the cooldown can reflect a reposted ID.
            if key in stale:
                marker=stale[key]
                if (row.get("date") and row.get("date")==marker.get("index_date") or
                    not row.get("date") and (number!=0 or now<dt.datetime.fromisoformat(marker["checked"])+dt.timedelta(hours=24))):
                    marker["seen"]=today.isoformat()
                    continue
                del stale[key]
            current[key]=row
            entry=history.setdefault(key,{"first":now.isoformat()})
            if row.get("date") and entry.get("index_date",entry.get("date")) and entry.get("index_date",entry.get("date"))!=row["date"]:
                for field in ("checked","result","posted_at","delivery_key","retry_after"):
                    entry.pop(field,None)
            entry.update(seen=today.isoformat(),index=i,page=number,last_seen=now.isoformat())
            if row.get("date"):
                entry["index_date"]=row["date"]
                if not entry.get("posted_at"):
                    entry["date"]=row["date"]
        return raw,counts,good

    indexes=[board["index"],*board.get("extra_indexes",[])]
    last_census=timestamp(memory.get("last_census"))
    targeted=bool(firm=="deloitte" and board.get("targeted_recheck") and last_census
                  and now-last_census<dt.timedelta(hours=8)
                  and sum(v.get("result") not in FINAL for v in history.values())>40)
    if targeted:
        report["scan_mode"]="targeted_recent_recheck"
        # Recent pending pages only; live membership is required again.
        scores={}
        for entry in history.values():
            if entry.get("result") not in FINAL or entry.get("delivery_key") in queued_keys:
                i,n=entry.get("index",0),entry.get("page",0)
                if i<len(indexes):
                    scores[(i,n)]=scores.get((i,n),0)+1
        targets=list(dict.fromkeys([(i,0) for i in range(len(indexes))]+
              sorted(scores,key=lambda k:(-scores[k],-k[1]))[:5]))
        for i,n in targets:
            try:
                _,_,good=visit(i,n,indexes[i])
                diagnostics.append(dict(index=i,page=n,layout_ok=good,stable_prefix=False))
            except (OSError,RuntimeError,ValueError) as exc:
                report["last_error"]=oc.error_fields(exc)
                report["errors"]+=1
                if getattr(exc,"code",None) in (401,403,429) or str(exc)=="robots disallowed":
                    raise
                if isinstance(exc,TimeoutError):
                    break
    elif firm=="deloitte":
        report["scan_mode"]="dated_census"
        memory["last_census"]=now.isoformat()
        # Each dated index starts at page one. A resumable offset is used only
        # if the prior pass timed out; it never counts as contiguous coverage.
        resumes=memory.setdefault("recent_resume",{})
        for i,index in enumerate(indexes):
            d=dict(index=i,pages=0,window_rows=0,boundary=False,ordered=True,
                   count_drift=False,duplicate_rows=0,unknown_dates=0,layout_ok=True)
            diagnostics.append(d)
            seen=set()
            last_date=None
            first_count=None
            resume=max(0,int(resumes.get(str(i),0)))
            d["resumed"]=resume>1
            number=0
            try:
                while number<250:
                    raw,counts,good=visit(i,number,index)
                    d["pages"]+=1
                    d["layout_ok"] &= good
                    if not good:
                        d["reason"]="page_layout_unverified"
                        break
                    if first_count is None:
                        first_count=(counts[2],counts[4])
                    elif first_count!=(counts[2],counts[4]):
                        d["count_drift"]=True
                    d["duplicate_rows"]+=len(seen&set(raw))
                    for _,date in raw.values():
                        if not date:
                            d["unknown_dates"]+=1
                            d["ordered"]=False
                        elif last_date and date>last_date:
                            d["ordered"]=False
                        if date:
                            last_date=date
                    d["window_rows"]+=sum(key not in seen and bool(date and cutoff<=date<=today.isoformat()) for key,(_,date) in raw.items())
                    seen.update(raw)
                    # Only trust chronological order of the explicitly dated,
                    # sorted, contiguous observed prefix. A resumed scan is not proof.
                    old_page=bool(raw and all(date and date<cutoff for _,date in raw.values()))
                    if (old_page and d["ordered"]) or counts[3]>=counts[4]:
                        d["boundary"]=True
                        d["reason"]="dated_cutoff" if old_page else "last_page"
                        resumes[str(i)]=0
                        break
                    number=resume if number==0 and resume>1 else number+1
                else:
                    d["reason"]="page_limit"
            except (OSError,RuntimeError,ValueError) as exc:
                d["error"]=oc.error_fields(exc)
                report["last_error"]=d["error"]
                if isinstance(exc,TimeoutError):
                    report.update(limited=True,limit_reason="index_time")
                    resumes[str(i)]=max(1,number-1)
                else:
                    report["errors"]+=1
                if getattr(exc,"code",None) in (401,403,429) or str(exc)=="robots disallowed":
                    raise
            d["prefix_complete"]=bool(d["boundary"] and d["ordered"] and d["layout_ok"] and not d["resumed"] and not d.get("error"))
            d["stable_prefix"]=bool(d["prefix_complete"] and not d["count_drift"] and not d["duplicate_rows"])
    else:
        # EY's search table lacks original dates. Revisit the newest page and
        # two contiguous frontier pages. Do NOT scan all historical index pages
        # simply to reach the advertised end.
        cursor=max(1,int(memory.get("recent_cursor",1)))
        d=dict(index=0,pages=0,cursor=cursor,boundary=False,layout_ok=True,
               reason="original_dates_not_exposed")
        diagnostics.append(d)
        retry_pages=[v.get("page",0) for v in history.values() if v.get("result")=="unresolved" and
                     (not v.get("retry_after") or timestamp(v["retry_after"])<=now)]
        searches=early_indexes(board)
        available={0:indexes[0],**{i+1:index for i,(_,index) in enumerate(searches)}}
        queue_limit=max(0,min(4,int(board.get("queue_recheck_pages",0))))
        queue_targets=queue_page_targets(history,queued_keys,memory,available,queue_limit) if queue_limit else []
        report["queue_pages_planned"]=len(queue_targets)
        report["queue_pages_checked"]=0
        # Always check the head and preserve at least one frontier page.
        # Then revisit up to four known backlog pages before remaining frontier.
        targets=list(dict.fromkeys([(0,0),(0,cursor),*queue_targets,(0,cursor+1),
                                   *((0,n) for n in retry_pages[:1])]))
        frontier_end=False
        seen_targets={}
        for i,number in targets:
            is_queue=(i,number) in queue_targets
            if frontier_end and not is_queue and i==0 and number!=0:
                continue
            try:
                if is_queue:
                    memory["queue_page_attempts"][f"{i}:{number}"]=now.isoformat()
                raw,counts,good=visit(i,number,available[i])
                seen_targets[(i,number)]=(counts,good)
                if is_queue:
                    report["queue_pages_checked"]+=1
                if i==0:
                    d["pages"]+=1
                    d["layout_ok"] &= good
                if counts and i==0 and number==0:
                    d["advertised_pages"]=counts[4]
                    if cursor>=counts[4]:
                        d["cursor"]=1
                        frontier_end=True
                if i==0 and number in (0,cursor,cursor+1) and (not good or counts and counts[3]>=counts[4]):
                    frontier_end=True
            except (OSError,RuntimeError,ValueError) as exc:
                report["last_error"]=oc.error_fields(exc)
                if isinstance(exc,TimeoutError):
                    report.update(limited=True,limit_reason="index_time")
                else:
                    report["errors"]+=1
                if getattr(exc,"code",None) in (401,403,429) or str(exc)=="robots disallowed":
                    raise
                if isinstance(exc,TimeoutError) or not queue_limit:
                    break
        # The main nationwide frontier is unchanged. One independent keyword
        # head page per run exposes early-career requisitions buried in EY's
        # undated general results. It is not a separate employer or new job ID.
        if searches and report["pages"] and not report.get("limited") and not report["errors"]:
            n=int(memory.get("early_career_rotation",0))%len(searches)
            term,index=searches[n]
            sub=dict(index=n+1,keyword=term,pages=0,boundary=False,layout_ok=False)
            diagnostics.append(sub)
            try:
                if (n+1,0) in seen_targets:
                    counts,good=seen_targets[(n+1,0)]
                else:
                    _,counts,good=visit(n+1,0,index)
                sub.update(pages=1,layout_ok=good,advertised_pages=counts[4] if counts else None)
                # An empty or malformed page does not certify zero vacancies.
                sub["status"]="partial" if sub["layout_ok"] else "no_confirmed_results"
                memory["early_career_rotation"]=(n+1)%len(searches)
            except (OSError,RuntimeError,ValueError) as exc:
                sub.update(status="error",error=oc.error_fields(exc))
                if getattr(exc,"code",None) in (401,403,429) or str(exc)=="robots disallowed":
                    raise
                if isinstance(exc,TimeoutError):
                    report.update(limited=True,limit_reason="index_time")
                else:
                    report["errors"]+=1
            report["early_career_search"]={**sub,"candidates":len(early_ids),"window_verified":False}
    if not report["pages"]:
        raise RuntimeError("no index available")
    report["window_indexes"]=diagnostics
    report["candidates"]=len(current)
    report["raw_current_ids"]=len(raw_current)
    report["window_index_dated"]=sum(bool(date and cutoff<=date<=today.isoformat()) for date in raw_current.values())
    report["window_index_unknown_dates"]=sum(date is None for date in raw_current.values())
    report["stage"]="details"

    # Unknown dates or still-fresh dated roles only. Re-check queued jobs for
    # current validity, and retry unresolved schemas at a bounded cadence.
    def due(key):
        entry=history[key]
        return not entry.get("retry_after") or now>=dt.datetime.fromisoformat(entry["retry_after"])
    pending=[k for k in current if history[k].get("result") not in FINAL and due(k)]
    pending.sort(key=lambda k:(history[k]["page"]!=0,history[k].get("first",""),history[k]["page"]))
    if firm=="deloitte":
        recent=sorted(pending,key=lambda k:current[k].get("date",""),reverse=True)
        oldest=sorted(pending,key=lambda k:current[k].get("date",""))
        pending=list(dict.fromkeys(k for pair in zip(recent,oldest) for k in pair))
    queued=sorted((k for k in current if history[k].get("delivery_key") in queued_keys and history[k].get("result")=="verified"),
                  key=lambda k:(history[k].get("date",""),history[k].get("checked","")))
    repeats=[k for k in current if history[k].get("result")=="verified" and k not in queued and
             now-dt.datetime.fromisoformat(history[k]["checked"])>=dt.timedelta(hours=12)]
    order=list(pending)
    if early_ids:
        # Interleave at most ten early-career details into the regular queue;
        # no separate delivery identity and no weaker qualification/date gate.
        early_pending=[k for k in order if k in early_ids][:10]
        early_set=set(early_pending)
        order=[k for k in order if k not in early_set]
        for j,key in enumerate(early_pending):
            order.insert(min(len(order),2+j*4),key)
    cap=int(board.get("detail_limit",65))
    draining=bool(board.get("queue_recheck_pages") and queued)
    direct=[]
    if isinstance(queued_keys,dict):
        direct=[j for j in queued_keys.values()
                if j.get("source_board")==firm and j.get("source")=="Official employer careers"
                and oc.detail_id(j.get("link",""),firm)==str(j.get("source_job_id"))
                and str(j.get("source_job_id")) not in current and fresh(j,now)]
        direct.sort(key=lambda j:(j.get("date",""),j["key"]))
        direct=direct[:min(15,cap//4)]
    order=drain_order(order,queued,repeats,max(0,cap-len(direct)),draining)
    report["queued_recheck_candidates"]=len(queued)
    report["queued_rechecked"]=0
    report["queued_reverified"]=0
    if len(order)>cap:
        report.update(limited=True,limit_reason="detail_cap")
    jobs=[]
    report["direct_queue_checked"]=0
    report["direct_queue_reverified"]=0
    # Recheck approved detail URLs without rediscovering a paginated index.
    # Do not count these detail-only checks as index coverage; require a live
    # apply action plus exact title, date, employer and requisition identity.
    for queued_job in direct:
        row={"url":queued_job["link"],"title":queued_job["title"],"date":queued_job["date"],"location":queued_job["geo"]}
        try:
            markup,_=read(row["url"])
            report["direct_queue_checked"]+=1
            if not re.search(r"(?is)<(?:a|button)\b[^>]*>[^<]{0,80}\bapply(?: now| for (?:this|the) job)?\b",markup):
                continue
            job,result,_=detail_evidence(row,markup,firm,now)
            if job and job["key"]==queued_job["key"]:
                if not queued_job.get("legacy_key"): job.pop("legacy_key",None)
                jobs.append(job)
                report["direct_queue_reverified"]+=1
        except (OSError,RuntimeError,ValueError,TypeError,KeyError,AttributeError) as exc:
            report["last_error"]=oc.error_fields(exc)
            if isinstance(exc,TimeoutError) or getattr(exc,"code",None) in (401,403,429) or str(exc)=="robots disallowed":
                # Never continue other requests after a restriction.
                if not isinstance(exc,TimeoutError): report["errors"]+=1
                order=[]
                break
            report["errors"]+=1
    for key in order[:max(0,cap-len(direct))]:
        row=current[key]
        entry=history[key]
        try:
            markup,_=read(row["url"])
            job,result,raw_date=detail_evidence(row,markup,firm,now)
        except (OSError,RuntimeError,ValueError,TypeError,KeyError,AttributeError) as exc:
            report["last_error"]=oc.error_fields(exc)
            if isinstance(exc,TimeoutError):
                report.update(limited=True,limit_reason="detail_time")
                break
            report["errors"]+=1
            if getattr(exc,"code",None) in (401,403,429) or str(exc)=="robots disallowed":
                break
            continue
        report["checked"]+=1
        if key in queued:
            report["queued_rechecked"]+=1
            if job:
                report["queued_reverified"]+=1
        entry["attempts"]=entry.get("attempts",0)+1
        if raw_date:
            entry["posted_at"]=raw_date
            entry["date"]=timestamp(raw_date).date().isoformat()
        if result=="outside_window":
            stale[key]={"date":entry["date"],"index_date":row.get("date"),"checked":now.isoformat(),"seen":today.isoformat()}
            del history[key]
            report["outside_window"]=report.get("outside_window",0)+1
            continue
        entry["result"]=result
        if result=="unresolved":
            entry.pop("checked",None)
            entry["retry_after"]=(now+dt.timedelta(hours=4)).isoformat()
            report["unresolved_details"]=report.get("unresolved_details",0)+1
        else:
            entry["checked"]=now.isoformat()
            entry.pop("retry_after",None)
        if job:
            # Historical title-only deliveries cannot identify which prior
            # requisition was sent. Suppress only previously observed matches,
            # not genuinely new IDs with the same title.
            if not entry.get("legacy_delivery_key"):
                job.pop("legacy_key",None)
            else:
                job["legacy_key"]=entry["legacy_delivery_key"]
            jobs.append(job)
            entry["delivery_key"]=job["key"]
        elif result!="unresolved":
            report["rejected"]+=1

    if firm=="ey":
        # Advance only past evaluated frontier pages; unknown schema after
        # one attempt is recorded and not allowed to deadlock the window.
        # Two fully old pages provide a *heuristic*, never a certified cutoff,
        # because the index does not publish dates and can reorder.
        cursor=diagnostics[0]["cursor"]
        old_streak=int(memory.get("recent_old_streak",0))
        for number in (cursor,cursor+1):
            keys=page_ids.get((0,number),set())
            if not keys or not all(k in stale or k in history and
                     (history[k].get("result") in FINAL or history[k].get("attempts",0)>=1) for k in keys):
                break
            old_streak=old_streak+1 if all(k in stale for k in keys) else 0
            cursor=number+1
            if old_streak>=2:
                diagnostics[0].update(boundary=True,reason="two_old_pages_heuristic_not_certified")
                cursor,old_streak=1,0
                break
        if diagnostics[0].get("advertised_pages") and cursor>=diagnostics[0]["advertised_pages"]:
            cursor,old_streak=1,0
        memory["recent_cursor"]=cursor
        memory["recent_old_streak"]=old_streak
        diagnostics[0]["next_cursor"]=cursor
    current_recent=[k for k in current if k in history]
    unresolved=[k for k in current_recent if history[k].get("result") not in FINAL]
    report["known_candidates"]=len(history)
    report["pending"]=sum(v.get("result") not in FINAL for v in history.values())
    report["not_reobserved_pending"]=sum(v.get("result") not in FINAL and k not in current for k,v in history.items())
    report["recent_current_candidates"]=len(current_recent)
    report["recent_current_classified"]=len(current_recent)-len(unresolved)
    report["recent_current_verified"]=sum(history[k].get("result")=="verified" for k in current_recent)
    if "early_career_search" in report:
        report["early_career_search"].update(
            classified=sum(k in stale or history.get(k,{}).get("result") in FINAL for k in early_ids),
            verified=sum(history.get(k,{}).get("result")=="verified" for k in early_ids))
    report["window_verified"]=bool(firm=="deloitte" and diagnostics and
           all(d.get("stable_prefix") for d in diagnostics) and not unresolved and
           not report["window_index_unknown_dates"] and not report["errors"] and
           not report["not_reobserved_pending"])
    report["coverage"]="recent_window_observed_and_classified" if report["window_verified"] else "recent_window_partial_unverified"
    report["stage"]="finished"
    return jobs

def probe_ey_dates(board,now,budget=55):
    """Read a small ordered set of public EY details at page offsets to test
    whether original dates actually follow the configured search sort. A
    descending sample does not prove every intervening page is descending.
    """
    import re
    import time
    from urllib.robotparser import RobotFileParser
    host=oc.OFFICIAL["ey"][1]
    deadline=time.monotonic()+budget
    result=dict(status="partial",scope="ordered_detail_date_sample_not_census",
                samples=[],order_descending=None,cutoff_certified=False)
    try:
        rules=oc.fetch("https://"+host+"/robots.txt",host,deadline)
        if not re.search(r"(?im)^\s*user-agent\s*:",rules):
            raise RuntimeError("robots unavailable")
        rp=RobotFileParser()
        rp.parse(rules.splitlines())
        delay=max(1.5,rp.crawl_delay(oc.UA) or rp.crawl_delay("*") or 0)
        def read(url):
            if not oc.permitted(rules,url):
                raise RuntimeError("robots disallowed")
            if time.monotonic()+delay+2>=deadline:
                raise TimeoutError("scan budget reached")
            time.sleep(delay)
            return oc.fetch(url,host,deadline)
        today=now.astimezone(IST).date()
        for number in (0,4,9,19):
            url=oc.page_url(board["index"],"ey",number)
            markup=read(url)
            rows=oc.index_rows(markup,url,"EY",today,qualification_first=True,national_scope=True)
            raw,counts,good=observed_page(markup,url,"ey",number)
            if not good or not rows:
                result["reason"]="page_layout_unverified"
                break
            for offset in dict.fromkeys((0,len(rows)-1)):
                row=rows[offset]
                _,status,date=detail_evidence(row,read(row["url"]),"ey",now)
                result["samples"].append(dict(page=number+1,position=offset+1,
                    id=oc.detail_id(row["url"],"ey"),posted_at=date,status=status))
        else:
            result["status"]="sampled"
    except (OSError,RuntimeError,ValueError,TypeError,AttributeError,KeyError) as exc:
        result["error"]=oc.error_fields(exc)
        if getattr(exc,"code",None) in (401,403,429) or str(exc)=="robots disallowed":
            result["status"]="restricted"
    dates=[timestamp(s["posted_at"]) for s in result["samples"]]
    if len(dates)>1 and all(dates):
        result["order_descending"]=all(a>=b for a,b in zip(dates,dates[1:]))
    return result
