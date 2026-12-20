"""Read-only Big Four pilot, no Telegram or state mutation."""
import datetime as dt
import json
from pathlib import Path
from scripts import official_careers,external_careers
from scripts.ey_live_probe import main as ey_probe

def main():
    now=dt.datetime.now(dt.timezone.utc)
    cfg=json.loads(Path("config/sources.json").read_text())
    for board in cfg["official_employers"]:
        try:
            jobs=official_careers.collect(now,[board])
            print("BIG4_RESULT",board["id"],len(jobs),json.dumps([{"title":j["title"],"date":j["date"],"qualifications":j["qualifications"],"ca_required":j["ca_required"],"link":j["link"]} for j in jobs[:3]],ensure_ascii=False))
        except Exception as exc:
            print("BIG4_RESULT",board["id"],"collection error",type(exc).__name__)
    for board in cfg["external_employers"]:
        jobs=external_careers.collect(now,[board])
        print("BIG4_RESULT",board["id"],len(jobs),json.dumps([{"title":j["title"],"date":j["date"],"qualifications":j["qualifications"],"ca_required":j["ca_required"],"link":j["link"]} for j in jobs[:3]],ensure_ascii=False))
if __name__=="__main__":
    main()
