"""Render one private, static review file from trusted local data. No network."""
import argparse, sqlite3, json
from datetime import date,timedelta
from pathlib import Path
from urllib.parse import urlsplit
from engagement import campaign,slots
from sales import identities

def render(folder):
    def read(name):
        return json.loads((folder/name).read_text())
    config=read('phase3.json')
    day=config["day"]
    when=(date.fromisoformat(day)+timedelta(days=1)).isoformat()+"T00:00:00-05:00"
    times=slots(when,[(x["start"],x["end"]) for x in config["calendar"]])
    companies=read("companies.json")
    scenarios=read("scenarios.json")
    db=sqlite3.connect((folder/"sales2.sqlite").resolve().as_uri()+"?mode=ro",uri=True)
    records=[]
    approved={r['domain']:r for r in companies}
    for d in campaign(db,day):
        lead=json.loads(db.execute('select report from leads where id=?',(d['lead_id'],)).fetchone()[0])["lead"]
        domain=identities(lead)[0]
        if domain not in approved:continue
        co=approved[domain]
        url=urlsplit(co['url'])
        if (co['name']!=lead['name'] or url.scheme!='https' or url.hostname!='app.hubspot.com'
            or not url.path.endswith('/0-2/'+str(co['id']))):raise ValueError("recheck company match")
        records.append(dict(**co,city=lead['city'],trade=lead['trade'],ref=d['ref'],subject=d['subject'],
                            message=d['message'],email=d['to'],scene=scenarios[domain]))
    db.close()
    if len(records)!=len(companies) or len({x['id'] for x in records})!=len(records):
        raise ValueError("review changed or missing records before export")
    records.sort(key=lambda r:list(approved).index(r["domain"]))
    payload=dict(rows=records,day=day,times=times)
    return Path(__file__).with_name('desk.template').read_text().replace('__PAYLOAD__',json.dumps(payload).replace('<',r'\u003c'))

if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("folder",type=Path)
    p.add_argument("output",type=Path)
    a=p.parse_args()
    html=render(a.folder)
    a.output.write_text(html)
