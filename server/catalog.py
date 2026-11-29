"""Historical note catalog and imports from the user's reproduction workspace."""
import hashlib
import json
import re
import sqlite3
import sys
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

from store import db, dump, media, now, put, require, Problem
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from importers.classify import classify

URL = re.compile(r'https?://(?:www\.|m\.)?(?:xiaohongshu\.com|xhslink\.com)/[^\s<>\x22\x27]+',re.I)
NOTE_ID = re.compile(r'/(?:explore|discovery/item|item|user/profile/[a-f0-9]{24})/([a-f0-9]{24})(?=[/?#]|$)',re.I)
SORT = 'score DESC,id ASC'
def note_url(text):
    match=URL.search(str(text))
    require(match,'请输入小红书笔记链接或完整分享文本')
    url=match[0].rstrip('。；;,，）)')
    u=urlsplit(url)
    note=NOTE_ID.search(u.path)
    require(note or u.hostname in ('xhslink.com','www.xhslink.com') and u.path.strip('/'),'该链接未指向笔记')
    return url, note[1].lower() if note else 'link-'+hashlib.sha256(url.split('?')[0].encode()).hexdigest()[:24]

def tags(body):
    return list(dict.fromkeys(t.strip() for t in re.findall(r'#([^#\s\[，。！？、]{1,40})(?:\[话题\])?',body) if t.strip()))

def overview():
    with db() as c:
        exists=c.execute("SELECT 1 FROM sqlite_master WHERE name='catalog_notes'").fetchone()
        if not exists:return {'total':0,'observations':0,'unlinked':0,'tree':[],'top':[]}
        tree=[{'path':list(row[:3]),'total':row[3],'photo':row[4],'bodyCount':row[5]} for row in c.execute("SELECT root,branch,leaf,count(*),sum(kind='图文'),sum(length(trim(json_extract(data,'$.body')))>0) FROM catalog_notes GROUP BY 1,2,3 ORDER BY 4 DESC,1,2,3")]
        largest=next((v for v in tree if v['path'][0]!='待判' and v['path'][1]!='待细分' and v['photo']),None)
        if largest:
            ranks=[summarize(json.loads(row[0])) for row in c.execute('SELECT data FROM catalog_notes WHERE root=? AND branch=? AND leaf=? AND kind=\'图文\' AND score IS NOT NULL ORDER BY '+SORT+' LIMIT 10',largest['path'])]
        else:ranks=[]
        obs,unlinked=c.execute("SELECT count(*),sum(note_id='') FROM catalog_observations").fetchone()
        return {'total':sum(t['total'] for t in tree),'observations':obs,'unlinked':unlinked,'tree':tree,'top':ranks,'largest':largest}

def summarize(n):
    return {k:n.get(k) for k in ('id','url','title','body','author','path','kind','likes','comments','score','peakSpend','observations','metricSource')}

def listing(p):
    page=max(0,min(int(p.get('page',0)),100000))
    path=p.get('path') or [];require(isinstance(path,list) and len(path)<=3,'类目无效')
    cond=[];params=[]
    for col,v in zip(('root','branch','leaf'),path):
        cond.append(col+'=?');params.append(str(v))
    if p.get('query'):
        cond.append("(instr(json_extract(data,'$.title'),?)>0 OR instr(json_extract(data,'$.author'),?)>0 OR id=?)");params.extend([str(p['query'])]*3)
    where=' WHERE '+' AND '.join(cond) if cond else ''
    with db() as c:
        if not c.execute("SELECT 1 FROM sqlite_master WHERE name='catalog_notes'").fetchone():
            return {'total':0,'items':[]}
        total=c.execute('SELECT count(*) FROM catalog_notes'+where,params).fetchone()[0]
        rows=c.execute('SELECT data FROM catalog_notes'+where+' ORDER BY '+SORT+' LIMIT 40 OFFSET ?',(*params,page*40)).fetchall()
    return {'total':total,'items':[summarize(json.loads(row[0])) for row in rows]}

def safe_image(url):
    u=urlsplit(url);host=(u.hostname or '').lower()
    allowed=(host.endswith('.xhscdn.com') or re.fullmatch(r'[a-z0-9-]+\.oss[-.][a-z0-9-]+\.aliyuncs\.com',host))
    require(u.scheme in ('http','https') and allowed and not u.username and not u.password and u.port in (None,80,443),'解析结果含未识别的原图来源，请检查图片域名')
    return u._replace(scheme='https').geturl()

class MediaRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,newurl):
        target=safe_image(newurl)
        return super().redirect_request(req,fp,code,msg,headers,target)

def download(url):
    try:
        with urllib.request.build_opener(MediaRedirect()).open(safe_image(url),timeout=25) as r:
            return media(r.read(32*1024**2+1))
    except urllib.error.HTTPError as e:raise Problem(f'原图服务返回 HTTP {e.code}，请重新解析此笔记',422)
    except OSError:raise Problem('原图下载失败，请重试',502)

def ingest_parsed(p, source='一键复刻'):
    url,nid=note_url(p.get('url',''));title=str(p.get('title','')).strip();body=str(p.get('body','')).strip()
    urls=p.get('images')
    require(title and isinstance(urls,list) and 1<=len(urls)<=30,'未收到有效的原标题和原图')
    path=p.get('path',[])
    require(isinstance(path,list) and len(path) in (0,2,3) and all(isinstance(x,str) and x.strip() for x in path),'手动分类需填写一级和二级类目')
    urls=[safe_image(u) for u in urls]
    refs=[download(u) for u in urls]
    with db(True) as c:
        if c.execute("SELECT 1 FROM sqlite_master WHERE name='catalog_aliases'").fetchone():
            alias=c.execute('SELECT note_id FROM catalog_aliases WHERE alias=?',(nid,)).fetchone()
            if alias:nid=alias[0]
        n=None
        if c.execute("SELECT 1 FROM sqlite_master WHERE name='catalog_notes'").fetchone():
            n=c.execute('SELECT data FROM catalog_notes WHERE id=?',(nid,)).fetchone()
        historical=json.loads(n[0]) if n else {}
        prior=c.execute("SELECT data FROM objects WHERE kind='materials' AND json_extract(data,'$.noteId')=? ORDER BY updated DESC LIMIT 1",(nid,)).fetchone()
        m=json.loads(prior[0]) if prior else {'id':'xhs-'+nid,'created':now()}
        body=body or historical.get('body') or m.get('body','')
        chosen=path or historical.get('path') or m.get('categoryPath') or list(classify(dict(title=title,body=body,author='',subject='',originalCategory=''))[:3])
        m.update(noteId=nid,sourceUrl=url,title=title,body=body,tags=tags(body),images=refs,category=chosen[0],sub=' / '.join(chosen[1:]),categoryPath=chosen,
                 contentSource=source,mediaStatus='ready',fetchedAt=now())
        return put(c,'materials',m)

def stage_top():
    summary=overview()
    with db(True) as c:
        for rank,item in enumerate(summary['top'],1):
            n=json.loads(c.execute('SELECT data FROM catalog_notes WHERE id=?',(item['id'],)).fetchone()[0])
            prior=c.execute("SELECT data FROM objects WHERE kind='materials' AND json_extract(data,'$.noteId')=?",(n['id'],)).fetchone()
            m=json.loads(prior[0]) if prior else {'id':'xhs-'+n['id'],'noteId':n['id'],'sourceUrl':n['url'],'title':n['title'],'body':n['body'],
                'tags':tags(n['body']),'images':[],'category':n['path'][0],'sub':' / '.join(n['path'][1:]),'created':now(),'mediaStatus':'pending','contentSource':'工作簿快照'}
            m.update(categoryPath=n['path'],catalogId=n['id'],catalogRank=rank,engagement=n['score'],likes=n['likes'],comments=n['comments'],metricSource=n['metricSource'],author=n['author'],published=n['published'])
            put(c,'materials',m)

def dispatch(path,p):
    if path=='/api/catalog/overview':return overview()
    if path=='/api/catalog/search':return listing(p)
    if path=='/api/catalog/import':return ingest_parsed(p)
    raise Problem('没有这个接口',404)
