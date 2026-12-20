"""Conservative visible-text extraction for employer detail validation.

Never treat closure/help strings in scripts, styles or hidden templates as an
actual vacancy closure. Does not execute JavaScript or follow application links.
"""
from html.parser import HTMLParser
import re

class VisibleDetail(HTMLParser):
    VOID = {"area","base","br","col","embed","hr","img","input","link","meta","param","source","track","wbr"}
    BLOCK = {"main","section","article","div","p","li","ul","ol","br","h1","h2","h3","h4","h5","h6","dd","dt","td","tr","footer","header"}
    SKIP = {"script","style","template","head","noscript","svg"}
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack = []
        self.parts = []
        self.headings = []
        self.h1 = None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        hidden = bool((self.stack and self.stack[-1][1]) or tag in self.SKIP or "hidden" in a
                      or a.get("aria-hidden") == "true"
                      or re.search(r"display\s*:\s*none|visibility\s*:\s*hidden", a.get("style",""), re.I))
        if not hidden and tag in self.BLOCK:
            self.parts.append("\n")
        if not hidden and tag == "h1":
            self.h1 = []
        if tag not in self.VOID:
            self.stack.append((tag, hidden))
    def handle_data(self, value):
        if self.stack and self.stack[-1][1]:
            return
        self.parts.append(value)
        if self.h1 is not None:
            self.h1.append(value)
    def handle_endtag(self, tag):
        if not self.stack or not self.stack[-1][1]:
            if tag in self.BLOCK:
                self.parts.append("\n")
            if tag == "h1" and self.h1 is not None:
                self.headings.append(" ".join("".join(self.h1).split()))
                self.h1 = None
        for i in range(len(self.stack)-1,-1,-1):
            if self.stack[i][0] == tag:
                del self.stack[i:]
                break
    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in self.VOID:
            self.handle_endtag(tag)
    @property
    def text(self):
        return "\n".join(" ".join(line.split()) for line in "".join(self.parts).splitlines() if line.strip())

def visible_detail(markup):
    parser = VisibleDetail()
    parser.feed(markup)
    return parser

def labelled(text, label):
    pattern = re.compile(r"(?im)^\s*"+re.escape(label)+r"\s*:\s*([^\n]+)")
    return list(dict.fromkeys(m.strip() for m in pattern.findall(text) if m.strip()))
