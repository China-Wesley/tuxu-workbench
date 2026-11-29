"""Import a read-only OOXML export into the local workbench catalog."""
import argparse,collections,datetime,hashlib,html,json,re,sqlite3,sys
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZipFile
from urllib.parse import urlsplit,unquote
from classify import classify
KEYURL=re.compile(r'https?://(?:www\.|m\.|[a-z]+\.)?(?:xiaohongshu\.com|xhslink\.com)/[^\s"\'<>））]+',re.I)
NOTE=re.compile(r'/(?:explore|discovery/item|item|user/profile/[a-f\d]{24})/([a-f\d]{24})(?=[/?#\s]|$)',re.I)
IMG=re.compile(r'https?://[\w.-]+\.xhscdn\.com/[^\s\u3000\x00-\x1f,，\]\["<>\x27]+')
def text(v):return '' if v is None else str(v).strip()
def num(v):
 s=text(v).replace(',','')
 m=re.fullmatch(r'(\d+(?:\.\d+)?)(万|[wWkK千])?\+?',s)
 return float(m[1])*({'万':10000,'w':10000,'k':1000,'千':1000}.get((m[2] or '').lower(),1)) if m else None
def clean(s):
 s=text(s)
 if re.match(r'^(#(?:REF|N/A|VALUE|ERROR|DIV/0)|无法获取|未获取到|当前引用的|该响应数据|根据给定|无有效|解析失败|无符合|未提取到)',s):return ''
 return s
def extract(path, share_ids):
 sheets={}
 notes={}
 obs=[]
 with ZipFile(path) as z:
  wb=ET.fromstring(z.read('xl/workbook.xml'))
  rels={el.get('Id'):el.get('Target').lstrip('/') for el in ET.fromstring(z.read('xl/_rels/workbook.xml.rels'))}
  strings=[]
  if 'xl/sharedStrings.xml' in z.namelist():
   strings=[''.join(el.itertext()) for el in ET.fromstring(z.read('xl/sharedStrings.xml'))]
  for sheet in wb.findall('.//{*}sheet'):
   sn=sheet.get('name');rel=rels[sheet.get('{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id')]
   count=0;dropped=0
   with z.open(rel if rel.startswith('xl/') else 'xl/'+rel) as f:
    for _,row in ET.iterparse(f,events=('end',)):
     if not row.tag.endswith('}row'):continue
     rn=int(row.get('r'));cells={}
     for c in row:
      a=re.sub(r'\d','',c.get('r',''))
      v=c.find('{*}v');formula=c.find('{*}f')
      if c.get('t')=='s' and v is not None: value=strings[int(v.text)]
      elif formula is not None and 'HYPERLINK' in (formula.text or ''):value=formula.text
      elif c.get('t')=='inlineStr':value=''.join(t.text or '' for t in c.findall('.//{*}t'))
      else:value=v.text if v is not None else ''
      cells[a]=text(value)
     row.clear()
     if rn==1:head=cells;continue
     values={head.get(k,k):v for k,v in cells.items() if v}
     if not values:continue
     count+=1
     def pick(*keys):
      return next((clean(values[k]) for k in keys if k in values and clean(values[k])), '')
     joined=html.unescape(pick('链接','笔记链接','链接01')).replace('\\/','/')
     if 'security.feishu.cn/link/safety' in joined:joined=unquote(joined)
     urls=KEYURL.findall(joined)
     url=next(iter(urls),'').rstrip('),。；;')
     m=NOTE.search(url)
     noteid=(m[1].lower() if m else pick('笔记id','笔记ID','笔记ID提取')).strip()
     if not re.fullmatch('[a-fA-F0-9]{24}',noteid):noteid=''
     if not url and noteid:url='https://www.xiaohongshu.com/explore/'+noteid
     if not noteid and (not url or (not m and urlsplit(url).hostname not in ('xhslink.com','www.xhslink.com'))):
      dropped+=1
      obs.append(('',dict(sheet=sn,row=rn,state='无可识别笔记链接',title=pick('标题','笔记标题','文本 3.输出结果1'),body=pick('文案','笔记文案','文本 3.输出结果2'),subject=pick('科目','学科'),likes=pick('点赞'),comments=pick('评论'),spend=pick('消耗'),total=pick('点赞收藏评论'))))
      continue
     noteid=noteid or 'link-'+hashlib.sha256(url.split('?')[0].encode()).hexdigest()[:24]
     noteid=share_ids.get(noteid,noteid)
     raw=pick('扣子工作流调用.完整响应数据','文本 3.完整响应数据')
     try:j=json.loads(raw) if raw else {}
     except ValueError:j={}
     if not isinstance(j,dict):j={}
     title=pick('标题','笔记标题','标题（自动）','标题抓取','文本 3.输出结果1') or clean(j.get('title'))
     desc=pick('文案','笔记文案','文案（自动）','文本 3.输出结果2') or clean(j.get('desc') or j.get('content'))
     rawtype=text(j.get('type')).lower()
     typ=pick('素材类型','类型','素材类型提取').lower()
     video_url=str(j.get('videoUrl') or pick('视频链接'))
     if re.search(r'https?://[^\s]+\.mp4',video_url,re.I) or rawtype=='video':kind,confidence='视频',5
     elif rawtype=='normal':kind,confidence='图文',5
     elif typ in ('normal','图文','image','视频','video'):kind,confidence=('视频' if typ in ('视频','video') else '图文'),4
     elif re.search(r'\.mp4(?:,|$)',pick('视频'),re.I):kind,confidence='视频',3
     elif sn=='视频素材收集':kind,confidence='视频',2
     elif sn in ('图文素材收集','K12-图文-历史收集'):kind,confidence='图文',2
     elif pick('图片') or j.get('images'):kind,confidence='图文',1
     else:kind,confidence='未知',0
     imgs=j.get('images') or j.get('image_urls') or IMG.findall(pick('图片链接','图片链接抓取','链接-图片','自定义 AI 自动填充'))
     if not isinstance(imgs,list):imgs=[]
     imgs=list(dict.fromkeys(x for x in imgs if isinstance(x,str) and IMG.fullmatch(x)))
     account=pick('专业号','专业号（自动）','账号名称','发布账号','账号','项目') or text(j.get('nickname'))
     likes=num(pick('点赞','点赞（自动）') or j.get('likedCount'));comments=num(pick('评论','评论（自动）') or j.get('commentCount'))
     if sn.startswith('蜜橘爆量'):
      la=pick('点赞（自动）').split(',');co=pick('评论（自动）').split(',')
      if len(la)>1 or len(co)>1:
       pairs=[(num(a),num(b)) for a,b in zip(la,co)] if len(la)==len(co) else []
       pairs=[v for v in pairs if None not in v]
       likes,comments=max(pairs,key=sum) if pairs else (None,None)
      for key,val in [('account',account),('title',title)]:
       tokens=val.split(',')
       if len(tokens)>1 and len(set(tokens))==1:
        if key=='account':account=tokens[0]
        else:title=tokens[0]
     spend=num(pick('消耗') or pick('消耗（自动）'));total=num(pick('点赞收藏评论'))
     subject=pick('学科','科目');date=pick('时间');pub=pick('发布时间提取','发布时间（自动）','发布时间') or text(j.get('publish_time'))
     ob=dict(sheet=sn,row=rn,collected=date,likes=likes,comments=comments,spend=spend,total=total,subject=subject,kind=kind,rawLikes=pick('点赞','点赞（自动）'),rawComments=pick('评论','评论（自动）'))
     obs.append((noteid,ob))
     current=dict(id=noteid,url=url,title=title,body=desc,subject=subject,author=account,originalCategory=pick('分类'),kind=kind,kindStrength=confidence,
                  published=pub,images=imgs,observations=1,likes=likes,comments=comments,peakSpend=spend,aggregate=total,metricSource=f'{sn}!{rn}')
     if noteid not in notes:notes[noteid]=current;continue
     n=notes[noteid];n['observations']+=1
     for k in ('title','body','author','originalCategory','published','images'):
      if not n[k] and current[k]:n[k]=current[k]
     if not n['subject'] or n['subject']=='全科' and subject not in ('','全科'):n['subject']=subject or n['subject']
     if 'xsec_token=' in url and 'xsec_token=' not in n['url']:n['url']=url
     if confidence>n['kindStrength'] or confidence==n['kindStrength'] and kind=='视频':n.update(kind=kind,kindStrength=confidence)
     if spend is not None:n['peakSpend']=max(n['peakSpend'] or 0,spend)
     if total is not None:n['aggregate']=max(n['aggregate'] or 0,total)
     def weight(a,b):return (int(a is not None)+int(b is not None),(a or 0)+(b or 0))
     if weight(likes,comments)>weight(n['likes'],n['comments']):n.update(likes=likes,comments=comments,metricSource=current['metricSource'])
   sheets[sn]=[count,dropped]
 def signature(n):
  return tuple(re.sub(r'\s','',n[k]) for k in ('title','author','body'))
 by_content=collections.defaultdict(list)
 for k,n in notes.items():
  if not k.startswith('link-') and n['title'] and n['author'] and len(n['body'])>=30:by_content[signature(n)].append(k)
 aliases={}
 for k in list(notes):
  n=notes[k]
  if not k.startswith('link-'):continue
  hits=by_content.get(signature(n),[])
  if len(hits)!=1:continue
  canonical=notes[hits[0]];canonical['observations']+=n['observations']
  if n['kindStrength']>canonical['kindStrength']:canonical.update(kind=n['kind'],kindStrength=n['kindStrength'])
  if (n['likes'] is not None and n['comments'] is not None and
      (canonical['likes'] is None or canonical['comments'] is None or n['likes']+n['comments']>canonical['likes']+canonical['comments'])):
   for key in ('likes','comments','metricSource'):canonical[key]=n[key]
  for key in ('peakSpend','aggregate'):
   if n[key] is not None:canonical[key]=max(canonical[key] or 0,n[key])
  aliases[k]=hits[0];del notes[k]
 obs=[(aliases.get(k,k),v) for k,v in obs]
 share_ids.update(aliases)
 for n in notes.values():
  *n['path'],n['why']=classify(n)
  n['score']=int(n['likes']+n['comments']) if n['likes'] is not None and n['comments'] is not None else None
 return notes,obs,sheets

def load(path,dbpath,identities=None):
 share_ids=json.loads(identities.read_text()) if identities else {}
 notes,obs,sheets=extract(path,share_ids)
 with sqlite3.connect(dbpath,timeout=30) as c:
  c.executescript('''CREATE TABLE IF NOT EXISTS catalog_notes(id TEXT PRIMARY KEY,root TEXT,branch TEXT,leaf TEXT,kind TEXT,score INTEGER,data TEXT NOT NULL);
  CREATE INDEX IF NOT EXISTS catalog_tree ON catalog_notes(root,branch,leaf,kind,score);
  CREATE TABLE IF NOT EXISTS catalog_observations(workbook TEXT,sheet TEXT,rownum INTEGER,note_id TEXT,data TEXT NOT NULL,PRIMARY KEY(workbook,sheet,rownum));
  CREATE TABLE IF NOT EXISTS catalog_aliases(alias TEXT PRIMARY KEY,note_id TEXT NOT NULL);
  CREATE INDEX IF NOT EXISTS catalog_origin ON catalog_observations(note_id);
  CREATE TABLE IF NOT EXISTS catalog_imports(name TEXT PRIMARY KEY,data TEXT);''')
  for n in notes.values():
   c.execute('INSERT OR REPLACE INTO catalog_notes VALUES(?,?,?,?,?,?,?)',(n['id'],*n['path'],n['kind'],n['score'],json.dumps(n,ensure_ascii=False)))
  c.execute('DELETE FROM catalog_observations WHERE workbook=?',(path.name,))
  c.executemany('INSERT INTO catalog_observations VALUES(?,?,?,?,?)',((path.name,o['sheet'],o['row'],nid,json.dumps(o,ensure_ascii=False)) for nid,o in obs))
  c.executemany('INSERT OR REPLACE INTO catalog_aliases VALUES(?,?)',share_ids.items())
  c.execute("DELETE FROM catalog_notes WHERE NOT EXISTS (SELECT 1 FROM catalog_observations o WHERE o.note_id=catalog_notes.id)")
  c.execute('INSERT OR REPLACE INTO catalog_imports VALUES(?,?)',(path.name,json.dumps(sheets,ensure_ascii=False)))
 cnt=collections.Counter(tuple(n['path']) for n in notes.values() if n['kind']=='图文' and n['path'][0]!='待判' and n['path'][1]!='待细分')
 print('sheets',sheets,'observations',len(obs),'notes',len(notes),'kinds',collections.Counter(n['kind'] for n in notes.values()))
 print('root',collections.Counter(n['path'][0] for n in notes.values()),'largest photo leaves',cnt.most_common(12))
 print('largest all leaves',collections.Counter(tuple(n['path']) for n in notes.values() if n['path'][0]!='待判' and n['path'][1]!='待细分').most_common(10))
if __name__=='__main__':
 p=argparse.ArgumentParser();p.add_argument('xlsx',type=Path);p.add_argument('sqlite',type=Path);p.add_argument('--share-identities',type=Path);a=p.parse_args();load(a.xlsx,a.sqlite,a.share_identities)
