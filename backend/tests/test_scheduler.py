"""
tests/test_scheduler.py -- Phase 6B.1 scheduler tests.
Run: python tests/test_scheduler.py  (from D:\Bujji_AI\backend)
"""
from __future__ import annotations
import os, pathlib, sqlite3, sys, tempfile, time

_BACKEND = pathlib.Path(__file__).resolve().parent.parent
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))
import env_setup  # noqa
from platform_adapters.task_scheduler import InMemoryTaskScheduler, set_task_scheduler
set_task_scheduler(InMemoryTaskScheduler())

from datetime import datetime, timedelta, timezone
from memory.reminders import (
    ReminderStore, ReminderScheduler,
    IST, utc_now, utc_now_iso, to_utc_iso, parse_utc_iso, format_ist, ist_now,
)
from tools.schedule_tool import (
    _parse_duration_seconds, _parse_clock_time_ist, _parse_fire_time,
    _extract_intent, _detect_event_type, make_schedule_handler,
)

_PASS = _FAIL = 0
_ERRS = []

def ok(tid, label, cond, detail=""):
    global _PASS, _FAIL
    if cond: _PASS += 1; print(f"  PASS [{tid}] {label}")
    else:
        _FAIL += 1
        m = f"  FAIL [{tid}] {label}" + (f" | {detail}" if detail else "")
        _ERRS.append(m); print(m)

def make_db():
    tmp = tempfile.mktemp(suffix=".db", prefix="bjt_")
    c = sqlite3.connect(tmp)
    c.executescript("""CREATE TABLE IF NOT EXISTS reminders (
        id INTEGER PRIMARY KEY AUTOINCREMENT, user_id TEXT NOT NULL,
        message TEXT NOT NULL, remind_at TEXT NOT NULL,
        language TEXT DEFAULT 'en', repeat TEXT DEFAULT NULL,
        created_at TEXT NOT NULL, fired_at TEXT DEFAULT NULL, active INTEGER DEFAULT 1);""")
    c.commit(); c.close()
    return ReminderStore("u", pathlib.Path(tmp)), tmp


print("\n=== 1: IST ===")
t = datetime(2026,9,1,17,23,0,tzinfo=IST)
ok("1a","5:23PM IST=11:53AM UTC", to_utc_iso(t)=="2026-09-01T11:53:00")
ok("1b","format_ist has IST label","IST" in format_ist(datetime(2026,9,1,11,53,0)))
ok("1c","ist_now offset=5:30",ist_now().utcoffset()==timedelta(hours=5,minutes=30))


print("\n=== 2: Duration ===")
for phrase, exp in [
    ("after one minute",60),("in 10 minutes",600),("after 90 seconds",90),
    ("set a timer for 30 seconds",30),("timer for 10 minutes",600),
    ("set a timer for 1 hour",3600),("set a 5 minute timer",300),
]:
    s=_parse_duration_seconds(phrase)
    ok("2",f"{phrase!r}->{s}s",s==exp,f"expected {exp}")


print("\n=== 3: Clock Time (IST) ===")
for phrase, eh, em in [
    ("set an alarm at 5.23 p.m.",17,23),("set an alarm for 5:30 PM",17,30),
    ("set alarm at 7 PM",19,0),("wake me up at 6 AM",6,0),
    ("alarm at 8:30 AM",8,30),("remind me at midnight",0,0),("at noon",12,0),
]:
    t2=_parse_clock_time_ist(phrase)
    if t2 is None: ok("3",f"{phrase!r}->None",False,"returned None")
    else: ok("3",f"{phrase!r}->{t2.hour}:{t2.minute:02d}",t2.hour==eh and t2.minute==em,f"got {t2.hour}:{t2.minute:02d}")


print("\n=== 4: Event Type ===")
for phrase, exp in [
    ("Set an alarm after one minute","alarm"),("Set an alarm at 5.23 p.m.","alarm"),
    ("Wake me up at 6 AM","alarm"),("Set a timer for 10 minutes","timer"),
    ("Timer for 30 seconds","timer"),("Remind me at 7 PM to call mom","reminder"),
]:
    ok("4",f"{phrase!r}->{_detect_event_type(phrase)!r}",_detect_event_type(phrase)==exp,f"exp {exp!r}")


print("\n=== 5: Intent Extraction ===")
for phrase, etype, exp in [
    ("Remind me at 7 PM to call mom","reminder","call mom"),
    ("Remind me in 30 minutes to drink water","reminder","drink water"),
    ("Set a reminder for morning briefing","reminder","morning briefing"),
    ("Set an alarm for 6 AM","alarm","Alarm"),
    ("Set a timer for 10 minutes","timer","10-minute timer"),
    ("Set a timer for 30 seconds","timer","30-second timer"),
    ("Set a timer for 1 hour","timer","1-hour timer"),
]:
    got=_extract_intent(phrase,etype)
    ok("5",f"{phrase!r}->{got!r}",got==exp,f"exp {exp!r}")


print("\n=== 6: DB Persistence ===")
st,tmp_db=make_db()
try:
    ra=st.add("Alarm",ist_now()+timedelta(hours=1),event_type="alarm")
    ok("6a",f"add alarm #{ra}",ra>=1)
    rt=st.add("10-min",ist_now()+timedelta(minutes=10),event_type="timer")
    ok("6b",f"add timer #{rt}",rt>=1)
    rr=st.add("call mom",ist_now()+timedelta(hours=2),event_type="reminder")
    ok("6c",f"add reminder #{rr}",rr>=1)
    ok("6d","list alarm==1",len(st.list_active("alarm"))==1)
    ok("6e","list timer==1",len(st.list_active("timer"))==1)
    ok("6f","list reminder==1",len(st.list_active("reminder"))==1)
    ok("6g","list all==3",len(st.list_active())==3)
    ok("6h","cancel_all_by_type(timer)==1",st.cancel_all_by_type("timer")==1)
    ok("6i","timer gone",len(st.list_active("timer"))==0)
    ok("6j","cancel_by_keyword==1",st.cancel_by_keyword("call mom",event_type="reminder")==1)
    ok("6k","get_next(alarm) not None",st.get_next(event_type="alarm") is not None)
    # old row backward compat
    c2=sqlite3.connect(tmp_db); now_iso=utc_now_iso()
    c2.execute("INSERT INTO reminders (user_id,message,remind_at,created_at,active) VALUES ('u','old',?,?,1)",(now_iso,now_iso))
    c2.commit(); c2.close()
    ok("6l","old row=reminder via COALESCE",any(r["event_type"]=="reminder" for r in st.list_active()))
finally:
    st.close()
    try: os.unlink(tmp_db)
    except: pass


print("\n=== 7: Scheduler Fires ===")
st2,tmp2=make_db()
fired=[]
def cb(m,l,e): fired.append({"msg":m,"etype":e})
try:
    st2.add("test-fire",ist_now()+timedelta(seconds=1),event_type="timer")
    sc=ReminderScheduler(st2,cb); sc.start()
    t0=time.time()
    while time.time()-t0<8 and not fired: time.sleep(0.2)
    sc.stop()
    ok("7a","fired within 8s",len(fired)>=1)
    ok("7b","etype==timer",fired and fired[0]["etype"]=="timer")
    ok("7c","msg correct",fired and fired[0]["msg"]=="test-fire")
    ok("7d","deactivated after fire",len(st2.list_active("timer"))==0)
finally:
    st2.close()
    try: os.unlink(tmp2)
    except: pass


print("\n=== 8: schedule_tool Handler ===")
st3,tmp3=make_db()
try:
    h=make_schedule_handler(st3)
    r1=h("Set an alarm after one minute")
    ok("8a","alarm 'after one min'->success","Alarm set" in r1,r1[:80])
    r2=h("Set a timer for 30 seconds")
    ok("8b","timer '30s'->success","#" in r2 and "Timer set" in r2,r2[:80])
    r3=h("Remind me at 7 PM to call mom")
    ok("8c","reminder->success","#" in r3 and "call mom" in r3.lower(),r3[:80])
    r4=h("List my alarms")
    ok("8d","list alarms","alarm" in r4.lower(),r4[:80])
    r5=h("Cancel all timers")
    ok("8e","cancel timers","cancel" in r5.lower() or "1" in r5,r5[:80])
    # Bug2 regression
    r7=h("Set an alarm at 5.23 p.m.")
    ok("8f","Bug2: 5.23p.m.->Alarm set","Alarm set" in r7,r7[:80])
    alarms=st3.list_active(event_type="alarm")
    ok("8g","stored message=='Alarm'",all(a["message"]=="Alarm" for a in alarms),str([a["message"] for a in alarms]))
finally:
    st3.close()
    try: os.unlink(tmp3)
    except: pass


print("\n=== 9: Auto-Migration ===")
old_tmp=tempfile.mktemp(suffix=".db")
try:
    c=sqlite3.connect(old_tmp)
    c.executescript("""CREATE TABLE reminders(id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id TEXT NOT NULL,message TEXT NOT NULL,remind_at TEXT NOT NULL,
        language TEXT DEFAULT 'en',repeat TEXT DEFAULT NULL,created_at TEXT NOT NULL,
        fired_at TEXT DEFAULT NULL,active INTEGER DEFAULT 1);""")
    c.commit(); c.close()
    old_st=ReminderStore("u",pathlib.Path(old_tmp)); old_st.close()
    c2=sqlite3.connect(old_tmp)
    cols={row[1] for row in c2.execute("PRAGMA table_info(reminders)")}; c2.close()
    ok("9a","event_type col added","event_type" in cols)
finally:
    try: os.unlink(old_tmp)
    except: pass


print(f"\n{'='*60}")
total=_PASS+_FAIL
print(f"  RESULT: {_PASS}/{total} passed")
if _ERRS:
    print(f"\n  FAILURES ({_FAIL}):")
    [print(f"  {e}") for e in _ERRS]
    sys.exit(1)
else:
    print("  ALL TESTS PASSED")
