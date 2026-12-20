"""Extract factual vacancy metadata from lawfully obtained LinkedIn HTML.

Offline only. No HTTP calls, cookies, logins, browser impersonation or bypasses.
Unverified descriptions and posting dates are never fabricated.
"""
import argparse
import datetime as dt
import json
from html.parser import HTMLParser
from pathlib import Path
from scripts.linkedin_identification import identify_records

FIELDS = {
    "base-search-card__title": "title",
    "base-search-card__subtitle": "company",
    "job-search-card__location": "location",
    "job-search-card__salary-info": "salary_text",
}
VOID = {"area","base","br","col","embed","hr","img","input","link","meta","param","source","track","wbr"}

class CardParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack=[]
        self.card=None
        self.rows=[]

    def handle_starttag(self,tag,attrs):
        a=dict(attrs)
        classes=set((a.get("class") or "").split())
        urn=a.get("data-entity-urn") or ""
        root=self.card is None and urn.startswith("urn:li:jobPosting:")
        if root:
            self.card={"urn":urn}
        field=next((value for key,value in FIELDS.items() if key in classes),None)
        if self.card is not None:
            if tag=="time" and a.get("datetime"):
                self.card.setdefault("date_posted",a["datetime"])
            if tag=="a" and "base-card__full-link" in classes and a.get("href"):
                self.card.setdefault("job_url",a["href"])
        if tag not in VOID:
            self.stack.append((tag,root,field))

    def handle_startendtag(self,tag,attrs):
        self.handle_starttag(tag,attrs)
        if tag not in VOID:
            self.handle_endtag(tag)

    def handle_data(self,data):
        if self.card is None:
            return
        field=next((v[2] for v in reversed(self.stack) if v[2]),None)
        if field:
            self.card[field]=self.card.get(field,"")+" "+data

    def handle_endtag(self,tag):
        for index in range(len(self.stack)-1,-1,-1):
            if self.stack[index][0]!=tag:
                continue
            closed=self.stack[index:]
            del self.stack[index:]
            if any(v[1] for v in closed) and self.card is not None:
                self.rows.append(self.card)
                self.card=None
            break

def parse_cards(markup):
    parser=CardParser()
    parser.feed(markup)
    parser.close()
    return parser.rows

def preview(markup,now):
    rows=parse_cards(markup)
    records=identify_records(rows,now)
    return {"parsed_cards":len(rows),"eligible_candidates":len(records),
            "records":records,"mode":"offline_preview_no_telegram"}

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("html",type=Path,help="HTML obtained with permission")
    p.add_argument("--output",type=Path,default=Path("linkedin-preview.json"))
    args=p.parse_args()
    if args.html.stat().st_size>5_000_000:
        p.error("Input exceeds 5 MB")
    data=preview(args.html.read_text(encoding="utf-8"),dt.datetime.now(dt.timezone.utc))
    args.output.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding="utf-8")
    print(f"Parsed {data['parsed_cards']} cards; {data['eligible_candidates']} eligible candidates. No messages sent.")

if __name__=="__main__":
    main()
