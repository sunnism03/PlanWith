"""Loopback-only measurement against disposable bootJar/containers from run.sh."""
import concurrent.futures as cf
import csv, hashlib, json, math, os, socket, statistics, subprocess, threading, time, uuid
from collections import Counter
from pathlib import Path
from xml.sax.saxutils import escape
import jwt, pymysql, redis, requests

lab, out = Path(os.environ["LAB"]), Path(os.environ["OUT"])
db = pymysql.connect(host="127.0.0.1", user="root", password=os.environ["MYSQL_ROOT_PASSWORD"],
                     port=int(os.environ["SQL_PORT"]), binary_prefix=True, autocommit=True)
cache = redis.Redis(host="127.0.0.1", port=int(os.environ["REDIS_PORT"]))
def query(s, args=None):
    with db.cursor() as c:
        c.execute(s,args)
        return c.fetchall()

def dump(name, row):
    path = out/(name+'.csv')
    fresh = not path.exists()
    with path.open("a",newline="") as f:
        w = csv.DictWriter(f,fieldnames=list(row))
        if fresh: w.writeheader()
        w.writerow(row)

def start(v):
    global url, proc, port, schema
    schema = 'lab'+v.lower()
    query("CREATE DATABASE "+schema)
    query("USE "+schema)
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0))
        port = sock.getsockname()[1]
    url = 'http://127.0.0.1:%d/chatbot/message'%port
    env = dict(os.environ, SERVER_PORT=str(port), SERVER_ADDRESS='127.0.0.1',
               SPRING_DATASOURCE_URL='jdbc:mysql://127.0.0.1:'+os.environ['SQL_PORT']+'/'+schema+'?allowPublicKeyRetrieval=true&useSSL=false',
               SPRING_DATASOURCE_USERNAME='root',SPRING_DATASOURCE_PASSWORD=os.environ['MYSQL_ROOT_PASSWORD'],
               SPRING_JPA_HIBERNATE_DDL_AUTO='create',SPRING_DATASOURCE_HIKARI_MAXIMUMPOOLSIZE='20',
               SPRING_DATA_REDIS_HOST='127.0.0.1',SPRING_DATA_REDIS_PORT=os.environ['REDIS_PORT'],
               OPENAI_API_URL='http://127.0.0.1:1',OPENAI_MODEL='fixture',OPENAI_API_KEY='unused')
    log = lab/(v+'.log')
    proc = subprocess.Popen(['java','-Xmx600m','-jar',str(lab/(v+'.jar'))],env=env,
                            stdout=log.open('w'),stderr=subprocess.STDOUT)
    for _ in range(180):
        if proc.poll() is not None: break
        if 'Started ToDoWithMeApplication' in log.read_text(): return
        time.sleep(.5)
    print([s[:200] for s in log.read_text().splitlines() if 'Caused by:' in s or 'ERROR' in s][-5:])
    raise RuntimeError("server failed to start")

def identity(i):
    uid, cat = uuid.uuid4(),uuid.uuid4()
    mail = 'user%d@example.invalid'%i
    query("INSERT INTO users(user_id,nickname,role,email,passsword,provider,end_time) VALUES(%s,%s,'ROLE_USER',%s,'unused','ORIGIN','11:59:00')",
          (uid.bytes,'bench%d'%i,mail))
    query("INSERT INTO category(category_id,name,color,user_id) VALUES(%s,'bench','blue',%s)",(cat.bytes,uid.bytes))
    auth = jwt.encode(dict(email=mail,role='ROLE_USER',type='access',exp=int(time.time())+3600),
                      os.environ['SPRING_JWT_SECRET'],algorithm='HS256')
    return str(uid),str(cat),'Bearer '+auth

def encode(d):
    return json.dumps(d,separators=(',',':')).encode()

def seed(i,kind):
    global serial
    serial += 1
    user,cat,auth = people[i]
    t, key = str(uuid.uuid4()),str(uuid.uuid4())
    titles = ['batch%d-%d'%(serial,j) for j in range(2)]
    event = kind=='EVENT'
    base = dict(token=t,userId=user,chatbotReqDTO=dict(intention=kind,categoryId=cat,prompt="fixture"),
        chatbotEventRespDTO=[dict(title=x,startDate='2030-01-01',startTime='12:00:00',
          endDate='2030-01-01',endTime='13:00:00') for x in titles] if event else None,
        chatbotTodoRespDTO=None if event else [dict(title=x,date='2030-01-01',time=None) for x in titles])
    payload = dict(approvalState=None,proposalHash=None,proposalItemIds=None,**base)
    p = cache.pipeline()
    p.setex('chatbot_token:'+t,3600,key)
    p.setex('chatbot:'+key,3600,encode(base if v in 'AB' else payload))
    if v!='A':
        h = hashlib.sha256(encode(payload)).hexdigest()
        ids = [str(uuid.UUID(bytes=hashlib.md5(f'{t}:{kind}:{j}'.encode(),usedforsecurity=False).digest(),version=3)) for j in range(2)]
        payload.update(approvalState='READY',proposalHash=h,proposalItemIds=ids)
        p.setex('approval:{'+t+'}:proposal',3600,encode(payload))
    p.execute()
    return auth,t,kind

local = threading.local()
def call(fixture, gate=None, accept=True):
    auth,t,kind = fixture
    if not hasattr(local,'session'): local.session=requests.Session()
    if gate: gate.wait(timeout=30)
    begin = time.monotonic_ns()
    for attempt in range(1,13):
        try:
            r = local.session.post(url,params={'accept':str(accept).lower(),'isAlarmed':str(kind=='EVENT').lower()},
                   headers={'Authorization':auth},json={'token':t},timeout=15)
            code = r.status_code
            try: data = r.json().get('data') or {}
            except (ValueError,AttributeError): data = {}
        except requests.RequestException: code,data=0,{}
        if attempt==1: first = code
        if code!=202 or attempt==12: break
        time.sleep(min(.25,.005*2**(attempt-1)))
    ids = tuple(a['targetId'] for a in data.get('items',[]))
    return first,code,attempt,(time.monotonic_ns()-begin)/1e6,ids

def counts():
    return tuple(query('SELECT COUNT(*) FROM '+table)[0][0] for table in ['personal_todo','personal_event','alarm'])
def delta(before):
    return tuple(x-y for x,y in zip(counts(),before))
def counters():
    result = {}
    for digest,num in query("SELECT DIGEST_TEXT, COUNT_STAR FROM performance_schema.events_statements_summary_by_digest WHERE SCHEMA_NAME=%s",(schema,)):
        if not digest: continue
        sql = digest.lower().replace(chr(96), '')
        if sql.startswith('select') and ('performance_schema' in sql or 'count' in sql): continue
        for typ in ('select','insert','update','commit'):
            if sql.startswith(typ+' ') or sql==typ:
                result[typ]=result.get(typ,0)+num
                if typ=='select':
                    for table in ('chatbot_approval_ledger','chatbot_approval_item','users','category','personal_todo','personal_event'):
                        if 'from '+table+' ' in sql: result[table]=result.get(table,0)+num
    result['lock_ms']=int(query("SHOW GLOBAL STATUS LIKE 'Innodb_row_lock_time'")[0][1])
    return Counter(result)
def p95(vals):
    return sorted(vals)[math.ceil(len(vals)*.95)-1]

def wave(kind,n,mode,rep):
    before = counts()
    tokens = [seed(i%10,kind) for i in range(n if mode=='distinct' else 1)]
    original = call(tokens[0]) if mode=='replay' else None
    if original: before=counts()
    start_counts = counters()
    clock=[]
    gate=threading.Barrier(n+1,action=lambda:clock.append(time.monotonic()))
    futures=[pool.submit(call,tokens[i%len(tokens)],gate) for i in range(n)]
    gate.wait(timeout=30)
    begin=clock[0]
    results=[x.result() for x in futures]
    wall=(time.monotonic()-begin)*1000
    diff=counters()-start_counts
    td,ev,al=delta(before)
    expected = 0 if original else 2*len(tokens)
    ok=sum(x[1] in (200,201) for x in results)
    ids=[x[4] for x in results if x[4]]
    if original: ids.append(original[4])
    match = len(ids)==n+int(bool(original)) and all(len(x)==2 for x in ids) and (
        len(set(ids))==len(tokens))
    row=dict(variant=v,kind=kind,mode=mode,n=n,rep=rep,ok=ok,expected=expected,todo=td,event=ev,alarm=al,
             extra=td+ev-expected,first202=sum(x[0]==202 for x in results),idMatch=int(match),
             p95=round(p95([x[3] for x in results]),3),wall=round(wall,3),rps=round(ok*1000/wall,2))
    for k in ('select','insert','update','commit','lock_ms','users','category','chatbot_approval_ledger','chatbot_approval_item'):
        row[k]=diff[k]
    if rep:
        dump('waves',row)
        for i,x in enumerate(results):
            dump('requests',dict(variant=v,kind=kind,mode=mode,n=n,rep=rep,worker=i,first=x[0],last=x[1],attempts=x[2],ms=round(x[3],3)))
    if v in 'CD' and (ok!=n or not match or td+ev!=expected or al!=ev):
        print('ERROR correctness',row,Counter(x[1] for x in results))
        errors.append((v,kind,mode,n,rep))
    return row

def fault(kind,case):
    token=seed(0,kind)
    base=counts()
    table='personal_event' if kind=='EVENT' else 'personal_todo'
    lease='approval:{'+token[1]+'}:lease'
    forced=0
    if case=='second-write':
        query("CREATE TRIGGER fail_second BEFORE INSERT ON "+table+
              " FOR EACH ROW BEGIN IF NEW.title LIKE '%-1' THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='fixture'; END IF; END")
        try: a=call(token)
        finally: query("DROP TRIGGER fail_second")
        partial=delta(base)
        b=call(token)
    elif case=='expired':
        query("CREATE TRIGGER hold_first BEFORE INSERT ON "+table+
              " FOR EACH ROW BEGIN IF NEW.title LIKE '%-0' THEN DO SLEEP(0.45); END IF; END")
        try:
            f=pool.submit(call,token)
            if v in 'BD':
                for _ in range(200):
                    if cache.exists(lease): break
                    time.sleep(.005)
                time.sleep(.06)
                forced=int(cache.pexpire(lease,1))
                time.sleep(.03)
            else: time.sleep(.09)
            partial=delta(base)
            b=call(token)
            a=f.result()
        finally: query("DROP TRIGGER hold_first")
    elif case=='decision-race':
        gate=threading.Barrier(2)
        f=pool.submit(call,token,gate,True)
        b=call(token,gate,False)
        a=f.result()
        partial=delta(base)
    else:
        a=call(token)
        partial=delta(base)
        if case=='redis-loss':
            # Drop only this synthetic fixture's Redis keys after a successful commit.
            t=token[1]
            k=cache.get('chatbot_token:'+t)
            if k: cache.delete(b'chatbot:'+k)
            cache.delete('chatbot_token:'+t,'approval:{'+t+'}:proposal',lease)
        b=call(token)
    td,ev,al=delta(base)
    row=dict(variant=v,kind=kind,case=case,code1=a[1],code2=b[1],forced=forced,
             interimRows=sum(partial[:2]),interimAlarms=partial[2],rows=td+ev,alarms=al,
             sameIds=int(bool(a[4]) and a[4]==b[4]))
    dump('faults',row)
    print('fault',row)
    if case=='expired' and v in 'BD': assert forced
    if v in 'CD':
        if case=='decision-race':
            assert sorted([a[1],b[1]])==[201,409] and td+ev==(2 if a[1]==201 else 0)
        else:
            assert td+ev==2 and ev==al
            if case=='second-write': assert sum(partial)==0 and a[1]>=400 and b[1]==201
            else: assert row['sameIds'] and sorted([a[1],b[1]])==[200,201]

def jmeter():
    # One sequential thread group per population and item type. Discard warm-up by wave number.
    groups=[]
    before=counts()
    for n in (5,10):
        for kind in ('TODO','EVENT'):
            name=kind+str(n)
            lines=[]
            for wave_id in range(25):
                for i in range(n):
                    auth,t,_=seed(i,kind)
                    lines.append(auth+','+t)
            (lab/(name+'.txt')).write_text('\n'.join(lines)+'\n')
            groups.append(f'''<ThreadGroup guiclass="ThreadGroupGui" testclass="ThreadGroup" testname="{name}" enabled="true">
<stringProp name="ThreadGroup.on_sample_error">continue</stringProp>
<elementProp name="ThreadGroup.main_controller" elementType="LoopController">
<boolProp name="LoopController.continue_forever">false</boolProp><stringProp name="LoopController.loops">25</stringProp></elementProp>
<intProp name="ThreadGroup.num_threads">{n}</intProp><intProp name="ThreadGroup.ramp_time">0</intProp>
</ThreadGroup><hashTree>
<CSVDataSet guiclass="TestBeanGUI" testclass="CSVDataSet" testname="fixtures" enabled="true">
<stringProp name="filename">{lab}/{name}.txt</stringProp><stringProp name="variableNames">auth,token</stringProp>
<stringProp name="delimiter">,</stringProp><boolProp name="recycle">false</boolProp><boolProp name="stopThread">true</boolProp>
<stringProp name="shareMode">shareMode.all</stringProp></CSVDataSet><hashTree/>
<HeaderManager guiclass="HeaderPanel" testclass="HeaderManager" testname="headers" enabled="true">
<collectionProp name="HeaderManager.headers">
<elementProp name="" elementType="Header"><stringProp name="Header.name">Authorization</stringProp><stringProp name="Header.value">$__AUTH__</stringProp></elementProp>
<elementProp name="" elementType="Header"><stringProp name="Header.name">Content-Type</stringProp><stringProp name="Header.value">application/json</stringProp></elementProp>
</collectionProp></HeaderManager><hashTree/>
<SyncTimer guiclass="TestBeanGUI" testclass="SyncTimer" testname="wave" enabled="true">
<intProp name="groupSize">{n}</intProp><longProp name="timeoutInMs">15000</longProp></SyncTimer><hashTree/>
<HTTPSamplerProxy guiclass="HttpTestSampleGui" testclass="HTTPSamplerProxy" testname="{name}" enabled="true">
<boolProp name="HTTPSampler.postBodyRaw">true</boolProp>
<elementProp name="HTTPsampler.Arguments" elementType="Arguments"><collectionProp name="Arguments.arguments">
<elementProp name="" elementType="HTTPArgument"><boolProp name="HTTPArgument.always_encode">false</boolProp>
<stringProp name="Argument.value">{{"token":"$__TOKEN__"}}</stringProp><stringProp name="Argument.metadata">=</stringProp></elementProp>
</collectionProp></elementProp>
<stringProp name="HTTPSampler.domain">127.0.0.1</stringProp><stringProp name="HTTPSampler.port">{port}</stringProp>
<stringProp name="HTTPSampler.protocol">http</stringProp><stringProp name="HTTPSampler.path">/chatbot/message?accept=true&amp;isAlarmed={str(kind=='EVENT').lower()}</stringProp>
<stringProp name="HTTPSampler.method">POST</stringProp><boolProp name="HTTPSampler.use_keepalive">true</boolProp>
<stringProp name="HTTPSampler.connect_timeout">3000</stringProp><stringProp name="HTTPSampler.response_timeout">15000</stringProp>
</HTTPSamplerProxy><hashTree/></hashTree>''')
    xml='''<?xml version="1.0" encoding="UTF-8"?>
<jmeterTestPlan version="1.2" properties="5.0" jmeter="5.6.3"><hashTree>
<TestPlan guiclass="TestPlanGui" testclass="TestPlan" testname="Approvals" enabled="true">
<boolProp name="TestPlan.serialize_threadgroups">true</boolProp>
<elementProp name="TestPlan.user_defined_variables" elementType="Arguments"><collectionProp name="Arguments.arguments"/></elementProp>
</TestPlan><hashTree>'''+''.join(groups)+'''</hashTree></hashTree></jmeterTestPlan>'''
    path=lab/'plan.jmx'
    path.write_text(xml.replace('$__AUTH__','$'+'{auth}').replace('$__TOKEN__','$'+'{token}'))
    jtl=lab/(v+'.jtl')
    subprocess.run([lab/'apache-jmeter-5.6.3/bin/jmeter','-n','-t',path,'-l',jtl,'-j',lab/'jmeter.log'],
                   check=True,timeout=180,cwd=lab)
    data=list(csv.DictReader(jtl.open()))
    print('JMeter',v,len(data),Counter(x['responseCode'] for x in data),delta(before))
    assert len(data)==750
    for kind in ('TODO','EVENT'):
        for n in (5,10):
            rows=sorted((x for x in data if x['label']==kind+str(n)),key=lambda x:int(x['timeStamp']))
            assert len(rows)==25*n
            for i,x in enumerate(rows):
                dump('jmeter',dict(variant=v,kind=kind,n=n,wave=i//n,stamp=x['timeStamp'],ms=x['elapsed'],code=x['responseCode']))
    td,ev,al=delta(before)
    dump('jmeter_rows',dict(variant=v,todos=td,events=ev,alarms=al,success=sum(x['responseCode'] in ('200','201') for x in data)))
    if not ((td,ev,al)==(750,750,750) and all(x['responseCode']==('201' if v in 'CD' else '200') for x in data)): errors.append((v,'jmeter'))

errors=[]
def diagnose(v):
    import re
    lines=(lab/(v+'.log')).read_text().splitlines()
    counts=Counter()
    for line in lines:
        if 'Exception' in line or 'ERROR' in line or 'Caused by' in line:
            for key in re.findall(r'\b[\w.]+(?:Exception|Error)\b',line): counts[key]+=1
    print('Exception types',v,counts.most_common(12))
    for i,line in enumerate(lines):
        if 'NoSuchElementException' in line:
            print('Cold stack',v,[x.strip().split('(')[0][:140] for x in lines[i+1:i+36] if x.strip().startswith('at ')][:15])
            break
    for line in lines:
        if 'Caused by:' in line or 'Servlet.service()' in line:
            msg=re.sub(r'[A-Za-z0-9_-]{16,}|[0-9a-f-]{32,}|\S+@\S+','[redacted]',line)
            print('First exception',v,msg[:450])
            break

serial=0
with cf.ThreadPoolExecutor(max_workers=100) as pool:
    for v in 'ABCD':
        start(v)
        try:
            people=[identity(i) for i in range(10)]
            # Isolate servlet initialization. Keep failures visible even during warm-up.
            for kind in ['TODO','EVENT']:
                for index,n in enumerate([1,10,10,10,10,10]):
                    warm=wave(kind,n,'distinct',0)
                    dump('warmup',dict(index=index,**warm))
                    if warm['ok']!=n or warm['extra']!=0 or warm['event']!=warm['alarm']:
                        errors.append((v,kind,'warm',index))
                print('warm',warm)
            diagnose(v)
            jmeter()
            for rep in range(1,6):
                for kind in ['TODO','EVENT']:
                    for n in (5,10,100):
                        for mode in ('distinct','same','replay'):
                            wave(kind,n,mode,rep)
            for kind in ['TODO','EVENT']:
                for case in ['second-write','expired','redis-loss','decision-race']:
                    fault(kind,case)
            print('RESULT completed',v)
        finally:
            diagnose(v)
            proc.terminate()
            proc.wait(timeout=30)

assert not errors, errors[:10]
