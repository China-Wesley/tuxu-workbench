import re
from collections import Counter

SUBJECTS = {
    '数学':r'数学|數學|数理(?!化)|奥数|几何|计算能力|计算思维',
    '英语':r'英语|英文|自然拼读|新概念|背单词|英标|剑桥少儿|KET|PET',
    '语文':r'语文|作文|阅读写作|中文|文言文|古诗|大阅读|識字|拼音|识字|阅读理解',
    '物理':'物理','化学':'化学','生物':'生物','地理':'地理','历史':'历史','政治':r'政治|道法|道德与法治',
    '编程':r'编程|[Ss]cratch|信息学','艺术素养':r'美术|硬笔|书法|绘画|少儿口才|少儿舞蹈|少儿声乐',
}
STAGES={'高中':r'高中|高[一二三]|高考|新高一','初中':r'初中|初[一二三]|中考|[七八九7-9]年级|小升初','小学':r'小学|小学生|[一二三四五六1-6]年级|幼升小','学前':r'幼儿园|学龄前|幼小衔接|学前班'}
ADULT=[
 ('招录考试','公务员',r'考公|公考|国考|省考|公务员|行测|申论|国省考'),
 ('招录考试','事业单位',r'事业编|事业单位|事业联考|考编'),
 ('学历教育','考研',r'考研|研究生考试|考硕'),
 ('学历教育','成人学历',r'自考|成人高考|专升本|成考|学历提升'),
 ('资格考试','教师资格',r'教资|教师资格'),
 ('资格考试','财会金融',r'注册会计师|初级会计|中级会计|会计职称|CPA|CFA'),
 ('职业技能','电商运营',r'电商运营|小红书运营|直播带货|电商培训|做电商'),
 ('职业技能','数字技术',r'软件工程师|职场办公|数据分析师|AI办公|转行.*程序员'),
 ('兴趣生活','健康运动',r'太极|八段锦|养生|中老年健身'),
 ('兴趣生活','声音表达',r'成人声乐|成人唱歌|配音培训|播音主持培训|声音变现'),
 ('兴趣生活','摄影绘画',r'成人绘画|摄影课|摄影培训|手机摄影|水彩课'),
 ('外语','成人英语',r'成人英语|商务英语|职场英语|成人口语|上班族.{0,8}英语'),
 ('资格考试','职业资格',r'职业资格|营养师|健康管理师|消防工程师|执业药师|执业医师|经济师'),
]
OTHER=[('留学与国际教育','语言考试','雅思',r'雅思|IELTS'),('留学与国际教育','语言考试','托福',r'托福|TOEFL'),('留学与国际教育','升学服务','留学申请',r'留学申请|留学规划|出国留学'),('家庭教育','亲子教育','家庭指导',r'家庭教育指导|父母课堂|正面管教|亲子沟通课')]
def evidence_score(p,fields):
    return sum(w for text,w in fields if re.search(p,text,re.I))
def classify(n):
    title,author,body,subject=n['title'],n['author'],n['body'],n['subject']
    trusted=subject if len(subject)<34 and not re.search(r'根据|判断|响应|无法|无有效|不确定|未知',subject) else ''
    if not (title or body or author) and trusted in ('','全科','学科'):
        return ('待判','资料不足','缺少内容依据','缺少标题、正文及有效学科证据')
    info=[(title,8),(author,6),(trusted,7),(body[:1100],3)]
    for root,branch,leaf,pattern in OTHER:
        if evidence_score(pattern,info)>=6 or re.search(pattern,body[:160]):return root,branch,leaf,'标题、账号或课程关键词'
    for branch,leaf,pattern in ADULT:
        if evidence_score(pattern,info)>=6 or re.search(pattern,body[:200]):return '成人教育',branch,leaf,'课程或备考目标'
    if trusted in ['日语','俄语','德语','法语','韩语','西班牙语'] or re.search('日语|俄语|德语|法语|韩语',title):
        lang=next((l for l in ('日语','俄语','德语','法语','韩语','西班牙语') if l in trusted+title),'其他外语')
        return ('语言教育','第二外语',lang,'课程语种')
    if re.search(r'中老年|退休',title+author) and re.search(r'书法|唱歌|声乐|钢琴|朗诵|舞蹈|绘画',title+author+body[:200]):
        return ('成人教育','兴趣生活','艺术课程','年龄与授课内容')
    stage_fields=[(title,10),(author,6),(body[:1200],4),(trusted,6)]
    st={k:evidence_score(p,stage_fields) for k,p in STAGES.items()}
    maxstage=max(st.values())
    stage=[k for k,v in st.items() if v==maxstage and v]
    allstage = bool(re.search('小初高|初高中|小学到高中|小学.{0,2}初中.{0,2}高中',title+author))
    level='跨学段' if allstage or len(stage)>1 else stage[0] if stage else '学段未注明'
    ts={k:evidence_score(p,info) for k,p in SUBJECTS.items()}
    match=sorted([k for k,v in ts.items() if v],key=lambda k:-ts[k])
    multi=re.search(r'全科|多科|全学科|语数英|数理化|小四门',title+author) or (trusted in ('全科','理科','数理化','语数英','小四门') and (not match or max(ts.values())<13))
    if multi or (len(match)>1 and ts[match[0]]==ts[match[1]] and ts[match[0]]>=7):
        return ('K12教育','多学科',level,'多科或全科课程')
    if match:
        if match[0]=='英语' and not maxstage and re.search('成人|上班族|职场',title+author+trusted):return ('成人教育','外语','成人英语','受众和语种')
        return ('K12教育',match[0],level,'学科标签、标题、账号与学段词')
    if trusted=='成人教育' or n['originalCategory']=='成人教育':
        return ('成人教育','待细分','课程方向未明','来源分类')
    if maxstage or re.search('一对一|网校|学而思|作业帮|掌门|高途|猿辅导',author+title):
        return ('K12教育','综合辅导',level,'学段或教培产品')
    if n['originalCategory']=='K12':return ('K12教育','待细分','课程方向未明','来源分类')
    return ('待判','资料不足','课程方向未明','现有字段不能确定')
