"""Qualification-first employer eligibility, independent of job-title taxonomy."""
import hashlib
import html
import re
from scripts.preview_jobs import QUAL
from scripts.delivery_rules import CA_TOKEN, CA_TITLE, OPTIONAL, REQUIRED

PATTERNS={**QUAL,
    "BBA":r"\bbba\b|bachelor of business administration",
    "MBA":r"\bmba\b|master of business administration",
    "CA":QUAL["CA"]+r"|\bcertified CA\b|\bCA\b",
    "CMA":r"\bcma\b|\bicwa\b|\bicma\b|\bcima\b|cost (?:and management )?accountant",
    "CS":r"\bcompany secretar(?:y|ies)\b|\bCS\s+(?:inter|qualified|final)\b",
    "CPA":r"\bcpa\b|certified public accountant",
    "CFA":r"\bcfa\b|chartered financial analyst",
    "BBM":r"\bbbm\b|bachelor of business management",
    "PGDM":r"\bpgdm\b|postgraduate diploma in management",
    "Commerce degree":r"\b(?:commerce|finance|accounting|economics|business(?: administration| management)?)\s+(?:graduate|degree|qualification)\b|\b(?:bachelor|master|degree|graduate|postgraduate)(?:['’]s)?\s+(?:degree\s+)?(?:in|of)\s+(?:commerce|finance|accounting|economics|business(?: administration| management)?)\b",
    "Any graduate":r"\b(?:any|all)\s+(?:graduate|degree|discipline|stream|bachelor(?:'s)? degree)s?\b|\b(?:graduate|degree|bachelor(?:'s)? degree)\s+(?:in\s+)?(?:any|all)\s+(?:discipline|stream|field|subject)s?\b",
}
HEADING=re.compile(r"^(?:to qualify for (?:the|this) role(?:,? you must have)?|(?:minimum |essential |required |preferred |educational |academic |professional )?qualifications?(?: and experience)?|education(?:al requirements?)?|eligibility(?: criteria)?|requirements|key skills required|skills required|education and experience|what you must have|what you(?:'ll| will) need|what we(?:'re| are) looking for)\s*[:\-–]?\s*(.*)$",re.I)
END=re.compile(r"^(?:responsibilities|job (?:purpose|description)|key responsibilities|what sets you apart|what we offer|what working at EY offers|about (?:us|EY)|skills and attributes|experience|benefits|equal opportunity|company description)\s*[:\-–]?\s*$",re.I)
NEGATIVE=re.compile(r"\b(?:not (?:required|eligible|accepted|necessary|considered)|no (?:need for|requirement for)|excluding|except)\b",re.I)
INCIDENTAL=re.compile(r"\b(?:work(?:ing)? with|interact with|report(?:ing)? to|team of|support(?:ing)?|partner(?:ing)? with|manage a team of|clients? (?:are|include)|experience (?:with|in))\b",re.I)
ALTERNATIVE=re.compile(r"\b(?:or|alternatively|equivalent|any of|one of)\b|/|\b(?:ACCA|CMA|CIMA|ICWA|ICMA|CPA|CFA|MBA|BBA|B\.?\s*Com|M\.?\s*Com|CS|PGDM|BBM)\b",re.I)
CA_NOT_FULL=re.compile(r"\bCA\s+(?:drop[- ]?out|aspirant|student)\b",re.I)

def lines(raw):
    text=html.unescape(str(raw or ""))
    text=re.sub(r"</(?:p|li|div|h[1-6]|tr)>|<br\s*/?>","\n",text,flags=re.I)
    text=re.sub(r"<[^>]+>"," ",text)
    return [re.sub(r"\s+"," ",s).strip(" \t•*-") for s in text.splitlines() if s.strip()]

def matches(line):
    result=[]
    for n,p in PATTERNS.items():
        if n=="CA":
            # Bare CA alone is ambiguous (e.g. SAP CA, California).
            if re.search(QUAL["CA"]+r"|\bcertified CA\b|\bCA\b(?=\s*(?:[/,;)]|$))|\bCA\s+(?:required|mandatory|preferred|or\b)",line,re.I):
                result.append(n)
        elif re.search(p,line,re.I):
            result.append(n)
    return result

def classify(title,raw):
    """Return explicit eligibility labels and conservative mandatory-CA flag.
    A technical title is not disqualifying when commerce eligibility is explicit.
    """
    found=set()
    mandatory=[]
    requirements=[]
    ca_alternatives=False
    in_section=False
    preferred_section=False
    for line in (part.strip() for item in lines(raw) for part in item.split(";") if part.strip()):
        if END.fullmatch(line):
            in_section=False
            preferred_section=False
            continue
        m=HEADING.match(line)
        if m:
            in_section=True
            preferred_section=bool(re.match(r"preferred",line,re.I))
            line=m.group(1).strip()
            if not line:
                continue
        if NEGATIVE.search(line):
            continue
        # A genuine credential followed by an experience requirement is not
        # an incidental mention. Keep the explicit credential clause; never
        # extract a credential only after "experience in", "work with", etc.
        incidental=INCIDENTAL.search(line)
        if incidental:
            prefix=line[:incidental.start()].strip()
            if not matches(prefix) or not (REQUIRED.search(prefix) or re.match(r"^(?:a\\s+|an\\s+|qualified\\s+|certified\\s+|minimum\\s+)?(?:B[.\\s-]*Com|M[.\\s-]*Com|BBA|MBA|BBM|PGDM|CA\\b|CMA|ACCA|CPA|CFA|CS\\b|chartered accountant|commerce graduate|any graduate|any degree|bachelor|master|degree)",prefix,re.I)):
                continue
            # Do not drop qualification alternatives or negative wording that
            # appear in the rest of the requirement.
            tail=line[incidental.start():]
            if matches(tail):
                continue
            line=prefix
        labels=matches(line)
        if not labels:
            continue
        # A qualification on its own line (e.g. B.Com preferred) is valid;
        # don't infer eligibility from a reference to someone else's degree.
        explicit=in_section or bool(REQUIRED.search(line) or OPTIONAL.search(line)) or bool(re.match(r"^(?:a\s+|an\s+|qualified\s+|certified\s+|minimum\s+|pursuing\s+)?(?:B[.\s-]*Com|M[.\s-]*Com|BBA|MBA|BBM|PGDM|CA\b|CMA|ACCA|CPA|CFA|CS\b|chartered accountant|commerce graduate|any graduate|any degree|bachelor|master|degree)",line,re.I))
        if not explicit:
            continue
        found.update(labels)
        stage = re.search(r"\bCA\s+(intermediate|inter|finalist|final|fresher|student|aspirant)\b",line,re.I)
        explicit_qualified = re.search(r"\b(?:qualified CA|chartered accountant)\b",line,re.I)
        display = [("CA "+("Intermediate" if stage[1].lower() in {"inter","intermediate"} else stage[1].title()) if stage else "Qualified CA" if explicit_qualified else "CA (stage unspecified)") if x=="CA" else x for x in labels]
        optional = bool(OPTIONAL.search(line) or preferred_section)
        alternative = bool(re.search(r"\bor\b|/|one of|any of|equivalent",line,re.I))
        joint = bool(re.search(r"\band\b",line,re.I))
        # Do not invent the relationship for complex or implicit clauses.
        condition = "preferred" if optional and not REQUIRED.search(line) else "alternative" if alternative and not joint and not optional else "required_all" if joint and REQUIRED.search(line) and not alternative and not optional else "required" if len(labels)==1 and REQUIRED.search(line) and not optional else "mentioned"
        entry={"condition":condition,"credentials":display}
        if entry not in requirements:
            requirements.append(entry)
        if "CA" in labels:
            if OPTIONAL.search(line) or preferred_section or ALTERNATIVE.search(line) or CA_NOT_FULL.search(line) or stage:
                ca_alternatives=True
            elif in_section or REQUIRED.search(line):
                mandatory.append(line)
        elif in_section and re.search(r"\b(?:or|alternatively|equivalent)\b",line,re.I):
            ca_alternatives=True
    if CA_TITLE.search(title or "") and not OPTIONAL.search(title) and not ALTERNATIVE.search(title):
        found.add("CA")
        if not re.search(r"\bCA\s+(?:inter|intermediate|finalist|final|fresher)\b|(?:semi|part)[- ]qualified",title,re.I):
            mandatory.append(title)
    return {"qualifications":[n for n in PATTERNS if n in found],
            "ca_required":bool(mandatory and not ca_alternatives), "eligibility_requirements":requirements,
            "eligibility_fingerprint":hashlib.sha256(" ".join(lines(raw)).casefold().encode()).hexdigest()}
