"""Local job tracker HTTP interface."""
import csv
import io
import os
import secrets
from pathlib import Path
from flask import Flask, request, jsonify, session, Response, render_template_string
import application_store as store
from database import init_db

def create_app(config=None):
    app = Flask(__name__, static_folder=None)
    app.config.update(SECRET_KEY=secrets.token_hex(32),
        MAX_CONTENT_LENGTH=1024*1024, SESSION_COOKIE_SAMESITE="Strict")
    app.config.update(config or {})
    if "DATABASE" not in app.config:
        local = os.getenv("LOCALAPPDATA")
        if local:
            root = Path(local)
        else:
            try:
                root = Path.home()
            except RuntimeError as exc:
                raise RuntimeError("Configure DATABASE when no user data directory is available.") from exc
        app.config["DATABASE"] = str(root / "JobApplicationTracker" / "tracker.sqlite3")
    db = app.config["DATABASE"]
    Path(db).parent.mkdir(parents=True, exist_ok=True)
    init_db(db)

    @app.before_request
    def csrf():
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            token = session.get("csrf")
            supplied = request.headers.get("X-CSRF-Token", "")
            if not token or not secrets.compare_digest(token.encode(), supplied.encode()):
                return jsonify(error="Invalid CSRF token"), 400

    @app.after_request
    def headers(response):
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Content-Security-Policy"] = "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
        return response

    @app.errorhandler(ValueError)
    def invalid(exc):
        return jsonify(error=str(exc)), 400

    @app.errorhandler(LookupError)
    def missing(exc):
        return jsonify(error=str(exc)), 404

    def body(allowed):
        data = request.get_json(silent=True)
        if not isinstance(data, dict) or set(data) - set(allowed):
            raise ValueError("Invalid request fields")
        return data

    @app.get("/csrf-token")
    def token():
        if "csrf" not in session:
            session["csrf"] = secrets.token_hex(32)
        return jsonify(csrf_token=session["csrf"])

    @app.get("/")
    def index():
        return render_template_string(HTML, statuses=store.STATUSES)

    @app.get("/static/style.css")
    def css():
        return Response(CSS, mimetype="text/css")

    @app.get("/static/app.js")
    def js():
        return Response(JS, mimetype="application/javascript")

    @app.get("/applications")
    def listing():
        archived = request.args.get("include_archived", "false").lower()
        if archived not in ("true", "false"):
            raise ValueError("Invalid archive filter")
        return jsonify(applications=store.search_applications(db, request.args.get("q", ""),
            request.args.get("status") or None, archived == "true"))

    @app.post("/applications")
    def create():
        fields = ("company", "job_title", "applied_date", "job_url", "status")
        data = body(fields)
        ident = store.create_application(db, **{key:data.get(key) for key in fields})
        return jsonify(application=store.get_application(db, ident)), 201

    @app.get("/applications/<int:ident>")
    def get(ident):
        item = store.get_application(db, ident)
        if item is None:
            raise LookupError("Application not found")
        return jsonify(application=item)

    @app.put("/applications/<int:ident>")
    def edit(ident):
        return jsonify(application=store.update_application(db, ident,
            **body(("company", "job_title", "applied_date", "job_url"))))

    @app.patch("/applications/<int:ident>/status")
    def status(ident):
        return jsonify(application=store.update_status(db, ident, body(("status",)).get("status")))

    @app.post("/applications/<int:ident>/archive")
    def archive(ident):
        return jsonify(application=store.archive_application(db, ident))

    @app.get("/applications/<int:ident>/history")
    def history(ident):
        return jsonify(history=store.get_status_history(db, ident))

    @app.get("/applications/<int:ident>/interviews")
    def interviews(ident):
        return jsonify(interviews=store.get_interviews(db, ident))

    @app.post("/applications/<int:ident>/interviews")
    def interview(ident):
        data = body(("scheduled_at", "location", "notes"))
        iid = store.add_interview(db, ident, data.get("scheduled_at"), data.get("location"), data.get("notes"))
        return jsonify(interview=next(x for x in store.get_interviews(db, ident) if x["id"] == iid)), 201

    @app.get("/upcoming-interviews")
    def upcoming():
        return jsonify(interviews=store.upcoming_interviews(db))

    @app.get("/statistics")
    def stats():
        return jsonify(statistics=store.statistics_by_status(db))

    @app.get("/export.csv")
    def export():
        fields = ("company", "job_title", "applied_date", "job_url", "status")
        def safe(value):
            text = "" if value is None else str(value)
            return "'" + text if text.lstrip().startswith(("=", "+", "-", "@")) or text.startswith(("\t", "\r", "\n")) else text
        out = io.StringIO(newline="")
        writer = csv.writer(out)
        writer.writerow(fields)
        for item in store.list_applications(db):
            writer.writerow([safe(item[key]) for key in fields])
        return Response(out.getvalue(), mimetype="text/csv",
            headers={"Content-Disposition":"attachment; filename=applications.csv"})
    return app

HTML = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Job tracker</title><link rel="stylesheet" href="/static/style.css"></head>
<body><main><h1>Job application tracker</h1><p id="message" role="status"></p>
<section><h2>Dashboard</h2><div id="stats"></div><h3>Upcoming interviews</h3><div id="upcoming"></div></section>
<section><h2>New application</h2><form id="create">
<label>Company<input name="company" required></label><label>Job title<input name="job_title" required></label>
<label>Applied date<input type="date" name="applied_date" required></label><label>Job URL<input type="url" name="job_url"></label>
<label>Status<select name="status" required><option value="">Choose status</option>{% for s in statuses %}<option>{{ s }}</option>{% endfor %}</select></label>
<button>Add application</button></form></section>
<section><h2>Applications</h2><form id="search"><label>Search<input name="q"></label>
<label>Status<select name="status"><option value="">All</option>{% for s in statuses %}<option>{{ s }}</option>{% endfor %}</select></label>
<label><input type="checkbox" name="include_archived"> Include archived</label><button>Search</button></form>
<p><a href="/export.csv">Export active applications</a></p><div id="applications"></div></section>
<section id="detail" hidden></section></main><script src="/static/app.js" defer></script></body></html>"""

CSS = """*{box-sizing:border-box}body{font:16px system-ui,sans-serif;background:#f1f5f9;color:#172033;margin:0}
main{max-width:1050px;margin:auto;padding:24px}section{background:white;padding:20px;margin:16px 0;border:1px solid #dbe3eb;border-radius:8px}
form{display:flex;flex-wrap:wrap;gap:12px;align-items:end}label{display:grid;gap:5px}input,select,button{font:inherit;padding:8px;border:1px solid #aab7c5;border-radius:4px}
button{background:#17456d;color:white;cursor:pointer}a{color:#17456d}article{padding:12px 0;border-bottom:1px solid #ddd;overflow-wrap:anywhere}#message{color:#8a321c;white-space:pre-wrap}#stats{display:flex;flex-wrap:wrap;gap:16px}"""

JS = """'use strict';
const $ = id => document.getElementById(id);
let token, selected = null;
const statuses = ['Applied','Interview','Offer','Rejected','Withdrawn'];
function el(tag,text,parent){const n=document.createElement(tag);if(text!==null)n.textContent=text;if(parent)parent.append(n);return n;}
function report(e){$('message').textContent=e.message||String(e);}
async function api(path,method='GET',data){
 const options={method,headers:{}};
 if(method!=='GET'){options.headers['X-CSRF-Token']=token;if(data!==undefined){options.headers['Content-Type']='application/json';options.body=JSON.stringify(data);}}
 const r=await fetch(path,options);const result=await r.json();if(!r.ok)throw Error(result.error||'Request failed');return result;
}
function action(parent,label,fn){const b=el('button',label,parent);b.type='button';b.onclick=()=>Promise.resolve().then(fn).catch(report);return b;}
function field(form,label,name,value='',type='text'){const l=el('label',label,form);const i=el('input',null,l);i.name=name;i.type=type;i.value=value??'';return i;}
function select(form,value){const l=el('label','Status',form),s=el('select',null,l);s.name='status';for(const v of statuses){const o=el('option',v,s);o.value=v;}s.value=value;return s;}
function submit(form,label,fn){el('button',label,form);form.onsubmit=async e=>{e.preventDefault();try{await fn(Object.fromEntries(new FormData(form)));$('message').textContent='Saved';}catch(err){report(err);}};}
async function refresh(){
 const f=$('search'),q=new URLSearchParams({q:f.elements.q.value,status:f.elements.status.value,include_archived:String(f.elements.include_archived.checked)});
 const [a,s,u]=await Promise.all([api('/applications?'+q),api('/statistics'),api('/upcoming-interviews')]);
 $('stats').replaceChildren();for(const [k,v] of Object.entries(s.statistics))el('span',k+': '+v,$('stats'));
 $('upcoming').replaceChildren();for(const i of u.interviews)el('p',i.scheduled_at+' | '+i.company+' | '+i.job_title,$('upcoming'));
 if(!u.interviews.length)el('p','No upcoming interviews',$('upcoming'));
 $('applications').replaceChildren();for(const i of a.applications){const row=el('article',null,$('applications'));el('p',i.company+' | '+i.job_title+' | '+i.status+' | '+i.applied_date+(i.archived?' | Archived':''),row);action(row,'View',()=>detail(i.id));}
 if(!a.applications.length)el('p','No matching applications',$('applications'));
}
async function detail(id){
 selected=id;const base='/applications/'+id;
 const [a,h,i]=await Promise.all([api(base),api(base+'/history'),api(base+'/interviews')]);if(selected!==id)return;
 const v=a.application,d=$('detail');d.hidden=false;d.replaceChildren();el('h2',v.company+' — '+v.job_title,d);el('p',v.status+' | '+v.applied_date+(v.archived?' | Archived':''),d);
 if(v.job_url){const link=el('a',v.job_url,d);link.href=v.job_url;link.rel='noopener noreferrer';}
 if(!v.archived){
 const f=el('form',null,d);field(f,'Company','company',v.company).required=true;field(f,'Job title','job_title',v.job_title).required=true;field(f,'Applied date','applied_date',v.applied_date,'date').required=true;field(f,'Job URL','job_url',v.job_url,'url');
 submit(f,'Save details',async data=>{await api(base,'PUT',data);await refresh();await detail(id);});
 const sf=el('form',null,d);select(sf,v.status);submit(sf,'Change status',async data=>{await api(base+'/status','PATCH',data);await refresh();await detail(id);});
 action(d,'Archive',async()=>{if(confirm('Archive this application? History and interviews are preserved.')){await api(base+'/archive','POST');await refresh();await detail(id);}});
 const inf=el('form',null,d);field(inf,'Interview time with offset (e.g. 2027-01-10T10:00:00+02:00)','scheduled_at').required=true;field(inf,'Location','location');field(inf,'Notes','notes');submit(inf,'Add interview',async data=>{await api(base+'/interviews','POST',data);await refresh();await detail(id);});
 }
 el('h3','Status history',d);for(const x of h.history)el('p',x.changed_at+' | '+(x.from_status||'Initial')+' → '+x.to_status,d);
 el('h3','Interviews',d);for(const x of i.interviews)el('p',[x.scheduled_at,x.location,x.notes].filter(Boolean).join(' | '),d);
}
async function start(){token=(await api('/csrf-token')).csrf_token;
 $('create').onsubmit=async e=>{e.preventDefault();try{await api('/applications','POST',Object.fromEntries(new FormData(e.target)));e.target.reset();await refresh();$('message').textContent='Application added';}catch(err){report(err);}};
 $('search').onsubmit=e=>{e.preventDefault();refresh().catch(report);};await refresh();}
start().catch(report);
"""
