"""Structured JobPosting extraction, adapted from public scraper design patterns.

Works with locally supplied authorized HTML and approved official career pages.
Does not fetch job aggregators or infer posting dates from discovery time.
"""
import datetime as dt
import hashlib
import html
import json
import re
from html.parser import HTMLParser
from urllib.parse import urljoin,urlsplit,urlunsplit
from scripts.preview_jobs import clean,timestamp,QUAL
from scripts.delivery_rules import commerce_match,required_ca,fresh,experience_text
from scripts.employer_qualifications import classify
from scripts.youth4work import FEE
from scripts.lever_jobs import INDIA

class StructuredParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=False)
        self.capture=False
        self.parts=[]
        self.items=[]
    def handle_starttag(self,tag,attrs):
        if tag=="script" and (dict(attrs).get("type") or "").lower()=="application/ld+json":
            self.capture=True
            self.parts=[]
    def handle_data(self,data):
        if self.capture:
            self.parts.append(data)
    def handle_endtag(self,tag):
        if tag=="script" and self.capture:
            self.capture=False
            try:
                self.items.append(json.loads("".join(self.parts)))
            except (ValueError,TypeError):
                pass

def nodes(value):
    if isinstance(value,list):
        for item in value:
            yield from nodes(item)
    elif isinstance(value,dict):
        kind=value.get("@type")
        if kind=="JobPosting" or isinstance(kind,list) and "JobPosting" in kind:
            yield value
        if "@graph" in value:
            yield from nodes(value["@graph"])

def extract(markup):
    p=StructuredParser()
    p.feed(markup)
    return [j for item in p.items for j in nodes(item)]


class MicrodataParser(HTMLParser):
    """Capture the SAP JobPosting itemprop fields seen on actual EY pages."""
    VOID={"area","base","br","col","embed","hr","img","input","link","meta","param","source","track","wbr"}
    FIELDS={"title","datePosted","validThrough","description","hiringOrganization","addressCountry","addressLocality","addressRegion","streetAddress","employmentType"}
    BLOCK={"p","li","div","h1","h2","h3","h4","h5","h6","br","tr"}
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack=[]
        self.fields={}
        self.job_scope=False
    def handle_starttag(self,tag,attrs):
        a=dict(attrs)
        if "JobPosting" in str(a.get("itemtype","")):
            self.job_scope=True
        if tag in self.BLOCK:
            self.handle_data("\n")
        keys=[k for k in str(a.get("itemprop","")).split() if k in self.FIELDS]
        val=a.get("content") or a.get("datetime")
        if val:
            for k in keys:
                self.fields.setdefault(k,[]).append(val)
            keys=[]
        if tag not in self.VOID:
            self.stack.append((tag,keys,[]))
        elif keys and a.get("value"):
            for k in keys:
                self.fields.setdefault(k,[]).append(a["value"])
    def handle_startendtag(self,tag,attrs):
        self.handle_starttag(tag,attrs)
        if tag not in self.VOID:
            self.handle_endtag(tag)
    def handle_data(self,data):
        for _,keys,parts in self.stack:
            if keys:
                parts.append(data)
    def handle_endtag(self,tag):
        if tag in self.VOID:
            return
        if tag in self.BLOCK:
            self.handle_data("\n")
        for i in range(len(self.stack)-1,-1,-1):
            if self.stack[i][0]==tag:
                frames=self.stack[i:]
                del self.stack[i:]
                for _,keys,parts in frames:
                    for k in keys:
                        value="".join(parts).strip()
                        if value:
                            self.fields.setdefault(k,[]).append(value)
                break

def microdata_fields(markup):
    p=MicrodataParser()
    p.feed(markup)
    return p.fields,p.job_scope

def extract_microdata(markup,page,company,index_location=""):
    fields,scope=microdata_fields(markup)
    def one(key):
        values=list(dict.fromkeys(clean(v) for v in fields.get(key,[]) if clean(v)))
        return values[0] if len(values)==1 else ""
    title,date,geo,city=(one(k) for k in ("title","datePosted","addressCountry","addressLocality"))
    street=one("streetAddress")
    # Deloitte uses a single streetAddress field; verify against the dated official index.
    if not city and not geo and company=="Deloitte" and urlsplit(page).hostname=="southasiacareers.deloitte.com":
        index_match=re.fullmatch(r"(.+?),\s*(?:IN|India)",clean(index_location),re.I)
        street_match=re.fullmatch(r"(.+?)(?:,\s*(?:IN|India))?",street,re.I)
        if index_match and street_match and clean(index_match.group(1)).casefold()==clean(street_match.group(1)).casefold():
            city,geo=index_match.group(1),"IN"
    descriptions=list(dict.fromkeys(v.strip() for v in fields.get("description",[]) if v.strip()))
    org=one("hiringOrganization")
    # The official host + exact posting path establishes employer identity;
    # if an explicit organization is present it must agree.
    if not (scope and title and date and city and geo and org and len(descriptions)==1):
        return []
    if org and company.casefold() not in org.casefold():
        return []
    def sap_date(value):
        if not value or timestamp(value):
            return value
        for fmt in ("%a %b %d %H:%M:%S UTC %Y","%b %d, %Y","%d %b %Y","%B %d, %Y","%d %B %Y"):
            try:
                parsed=dt.datetime.strptime(value,fmt)
                return parsed.replace(tzinfo=dt.timezone.utc).isoformat() if "%H" in fmt else parsed.date().isoformat()
            except ValueError:
                pass
        return ""
    date=sap_date(date)
    expiry_raw=one("validThrough")
    expiry=sap_date(expiry_raw)
    if not date or (expiry_raw and not expiry):
        return []
    return [{"@type":"JobPosting","title":title,"url":page,"datePosted":date,
             "hiringOrganization":{"name":company},"description":descriptions[0],
             "jobLocation":{"address":{"addressCountry":geo,"addressLocality":city,"addressRegion":one("addressRegion")}},
             "validThrough":expiry,"employmentType":one("employmentType")}]

def canonical_url(url,hosts):
    try:
        p=urlsplit(url)
        if p.scheme!="https" or p.hostname not in hosts or p.username or p.password or p.port not in (None,443):
            return ""
        return urlunsplit(("https",p.hostname,p.path,p.query,""))
    except (ValueError,TypeError):
        return ""

def locations(row):
    raw=row.get("jobLocation") or []
    if isinstance(raw,dict):
        raw=[raw]
    for loc in raw:
        if not isinstance(loc,dict):
            continue
        address=loc.get("address") or {}
        if not isinstance(address,dict):
            continue
        country=address.get("addressCountry")
        if isinstance(country,dict):
            country=country.get("name") or country.get("identifier")
        country=clean(country)
        city=clean(address.get("addressLocality"))
        state=clean(address.get("addressRegion"))
        place=", ".join(x for x in (city,state,country) if x)
        if country.casefold() in {"in","india"} or not country and INDIA.search(place):
            return place
    return ""

def normalise(row,page,company,hosts,now,source):
    if row.get("active") is False or str(row.get("status","open")).casefold() not in {"open","active","published"}:
        return None
    link=canonical_url(urljoin(page,str(row.get("url") or page)),hosts)
    if not link:
        return None
    org=row.get("hiringOrganization") or {}
    name=clean(org.get("name")) if isinstance(org,dict) else ""
    if not name or company and company.casefold() not in name.casefold():
        return None
    title=clean(row.get("title") or row.get("name"))
    geo=locations(row)
    raw=html.unescape(str(row.get("description") or ""))+"\nQualifications: "+str(row.get("qualifications") or "")+"\nEducation: "+str(row.get("educationRequirements") or "")
    body=clean(re.sub(r"<[^>]+>"," ",raw))
    eligibility=classify(title,raw)
    if not geo or not title or not eligibility["qualifications"] or FEE.search(body):
        return None
    date=row.get("datePosted")
    posted=timestamp(date)
    if not posted or not fresh({"date":posted.date().isoformat(),"posted_at":str(date),"expires_at":row.get("validThrough")},now):
        return None
    key=hashlib.sha256((title.casefold()+"|"+(company or name).casefold()+"|"+geo.casefold()).encode()).hexdigest()
    kind=row.get("employmentType")
    if isinstance(kind,list):
        kind=", ".join(str(x) for x in kind)
    return dict(key=key,title=title[:200],company=(company or name)[:150],geo=geo[:150],
                date=posted.date().isoformat(),posted_at=str(date),date_label="Posted",
                expires_at=row.get("validThrough"),link=link,source=source,
                qualifications=eligibility["qualifications"],
                eligibility_requirements=eligibility["eligibility_requirements"],eligibility_fingerprint=eligibility["eligibility_fingerprint"],
                ca_required=eligibility["ca_required"],level=experience_text(raw),
                kind=clean(kind) or "See listing",remote=False)

def naukri_preview(markup,page,now):
    hosts={"www.naukri.com","naukri.com"}
    if not canonical_url(page,hosts):
        return []
    found={}
    for row in extract(markup):
        job=normalise(row,page,None,hosts,now,"Naukri (unverified lead)")
        if job and re.search(r"/job-listings-",urlsplit(job["link"]).path):
            found[job["key"]]=job
    return list(found.values())
