import csv,sys,math
from pathlib import Path
from statistics import median
for folder in sys.argv[1:]:
    print(folder)
    def read(name):
        return list(csv.DictReader((Path(folder)/(name+'.csv')).open()))
    j,w=read('jmeter'),read('waves')
    for v in 'ABCD':
        rows=[x for x in w if x['variant']==v]
        print(v,*(sum(int(x[k]) for x in rows) for k in ('ok','extra','idMatch','first202')))
    for n in ('5','10','100'):
        for k in ('TODO','EVENT'):
            for v in 'ABCD':
                a=[x for x in j if (x['variant'],x['kind'],x['n'])==(v,k,n) and int(x['wave'])>=5]
                if a:
                    wall=max(int(x['stamp'])+int(x['ms']) for x in a)-min(int(x['stamp']) for x in a)
                    print(n,k,v,sorted(int(x['ms']) for x in a)[math.ceil(.95*len(a))-1],round(len(a)*1000/wall,2))
                if n=='100' or (n=='10' and v in 'CD'):
                    for mode in ('distinct','same','replay'):
                        r=[x for x in w if (x['variant'],x['kind'],x['n'],x['mode'])==(v,k,n,mode)]
                        print(n,k,v,mode,*(median(float(x[f]) for x in r) for f in ('p95','rps','lock_ms','select','insert','update','commit')))
