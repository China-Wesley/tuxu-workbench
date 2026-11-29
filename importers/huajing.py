"""Migrate captured product-detail forms without modifying the source workspace."""
import argparse
import json
import re
import sys
from pathlib import Path
from urllib.parse import urlsplit
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'server'))
from store import db,now,put
from classify import classify

LABELS={
 '请输入SPU编码':'SPU 编码','请输入产品名称':'产品名称','例如：护肤品、食品、电子产品':'画境品类','产品简要描述':'产品描述',
 '输入一个卖点':'核心卖点','输入一个痛点':'用户痛点','描述目标受众特征':'目标受众','输入一个禁用词':'禁用词','输入一个必含词':'必含词',
 '如：一周两次':'固定表达','如：*内容仅面向':'配图角标声明','如：孩子学了3个月':'家长好评素材','粘贴 1-5 篇':'历史文案',
 '如：高中英语':'学科 / 品类','如：高一~高三':'年级学段','如：高中生/偏科生':'目标人群','如：985/211高校背景老师':'师资身份',
 '如：线上一对一直播':'课程形式','如：掌门高中英语':'产品 / 品牌名'
}
def extract(doc):
    parsed=urlsplit(doc['url'])
    match=re.fullmatch(r'/studio/spu-detail/(\d+)/?',parsed.path)
    if parsed.hostname!='47.97.193.54' or not match:raise ValueError('来源不是画境产品详情')
    grouped={};raw=[];last=''
    for n in doc['items']:
        role=n['role'];label=n.get('label','');value=n.get('value','').strip()
        if role=='AXStaticText':
            last=(value or label).strip();continue
        if role not in ('AXTextField','AXTextArea','AXPopUpButton','AXComboBox','AXCheckBox'):continue
        if not value:continue
        key=next((name for prefix,name in LABELS.items() if label.startswith(prefix)),None) or last or label
        raw.append({'field':key,'placeholder':label,'value':value})
        values=grouped.setdefault(key,[])
        if value not in values:values.append(value)
    facts={k:'\n'.join(vals) for k,vals in grouped.items()}
    name=facts.get('产品名称')
    if not name:raise ValueError('产品表单缺少来源名称')
    if re.search(r'\bdemo\b|演示档案',name,re.I):return
    if '相框' in name:path=['家居生活','家居装饰','相框']
    elif '自由行' in name:path=['旅游出行','自由行','机酒套餐']
    elif '旅拍' in name:path=['旅游出行','目的地游','旅拍']
    else:
        path=list(classify(dict(title=name,body=facts.get('产品描述',''),author='',subject=facts.get('学科 / 品类',''),originalCategory=facts.get('画境品类','')))[:3])
    return dict(id='huajing-spu-'+match[1],name=name,product=name,category=path[0],sub=' / '.join(path[1:]),categoryPath=path,
                source=doc['url'],sourceSystem='画境',sourceId=match[1],sourceTitle=name,sourceNoteId='',facts=facts,sourceFields=raw)
def migrate(folder):
    files=sorted(folder.glob('[0-9]*.json'))
    profiles=[m for f in files if (m:=extract(json.loads(f.read_text())))]
    if len({p['id'] for p in profiles})!=len(profiles):raise ValueError('来源档案重复')
    with db(True) as c:
        for profile in profiles:
            r=c.execute("SELECT data FROM objects WHERE kind='customers' AND id=?",(profile['id'],)).fetchone()
            old=json.loads(r[0]) if r else {}
            if all(old.get(k)==v for k,v in profile.items()):continue
            put(c,'customers',{**old,**profile,'assets':old.get('assets',{}),'detailRevision':old.get('detailRevision',0)+1,'importedAt':now()})
    for p in profiles:print(p['sourceId'],p['name'],' / '.join(p['categoryPath']),len(p['sourceFields']))
if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('directory',type=Path);migrate(parser.parse_args().directory)
