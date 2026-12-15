"""Structured HR candidate archive helpers: 985/211 inference, profile extraction, SSRF-safe doc fetch, Excel/CSV import & export, and objective analytics."""
from __future__ import annotations

import csv
from datetime import date, datetime
import html as html_lib
import io
import ipaddress
import re
import socket
from urllib.parse import urlparse

import httpx
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from .deliberation import assert_no_automation_signals

# Complete list of China's 39 Project 985 universities
UNIVERSITIES_985: frozenset[str] = frozenset({
    '清华大学', '北京大学', '中国人民大学', '北京航空航天大学', '北京理工大学',
    '中国农业大学', '北京师范大学', '中央民族大学', '南开大学', '天津大学',
    '大连理工大学', '东北大学', '吉林大学', '哈尔滨工业大学', '复旦大学',
    '同济大学', '上海交通大学', '华东师范大学', '南京大学', '东南大学',
    '浙江大学', '中国科学技术大学', '厦门大学', '山东大学', '中国海洋大学',
    '武汉大学', '华中科技大学', '湖南大学', '中南大学', '国防科技大学',
    '中山大学', '华南理工大学', '四川大学', '重庆大学', '电子科技大学',
    '西安交通大学', '西北工业大学', '西北农林科技大学', '兰州大学',
})

_ALIASES_985: tuple[str, ...] = (
    '国防科学技术大学', '上海交大', '西安交大', '华南理工', '华中科大',
    '哈工大', '中科大', '北航', '北理工', '北师大', '华东师大',
)

# Common Project 211 universities (excluding 985)
UNIVERSITIES_211: frozenset[str] = frozenset({
    '北京交通大学', '北京工业大学', '北京科技大学', '北京化工大学', '北京邮电大学',
    '北京林业大学', '北京中医药大学', '北京外国语大学', '中国传媒大学', '中央财经大学',
    '对外经济贸易大学', '北京体育大学', '中国政法大学', '华北电力大学',
    '北京协和医学院', '河北工业大学', '太原理工大学', '内蒙古大学',
    '辽宁大学', '大连海事大学', '延边大学', '东北师范大学',
    '哈尔滨工程大学', '东北农业大学', '东北林业大学',
    '上海外国语大学', '上海财经大学', '华东理工大学', '东华大学', '上海大学', '海军军医大学',
    '苏州大学', '南京航空航天大学', '南京理工大学', '中国矿业大学', '河海大学',
    '江南大学', '南京农业大学', '中国药科大学', '南京师范大学',
    '安徽大学', '合肥工业大学', '福州大学', '南昌大学',
    '中国石油大学', '中国地质大学', '郑州大学',
    '武汉理工大学', '华中农业大学', '华中师范大学', '中南财经政法大学',
    '湖南师范大学', '暨南大学', '华南师范大学', '广西大学', '海南大学',
    '西南交通大学', '西南财经大学', '四川农业大学', '西南大学',
    '贵州大学', '云南大学', '西藏大学', '西北大学', '西安电子科技大学',
    '长安大学', '陕西师范大学', '空军军医大学', '青海大学', '宁夏大学',
    '新疆大学', '石河子大学', '天津医科大学',
})

_NON_985_UESTC_PREFIXES = ('西安电子科技大学', '杭州电子科技大学', '桂林电子科技大学')

_OVERSEAS_PATTERNS = re.compile(
    r'海外院校|海外留学|留学|(?<![A-Za-z])(?:MIT|Stanford|Harvard|Oxford|Cambridge|Imperial|UCL|NUS|NTU|ETH|HKU|CUHK|HKUST)(?![A-Za-z])'
    r'|University|Institute\s+of\s+Technology|College|香港大学|香港中文大学|香港科技大学|香港理工大学|香港城市大学|澳门大学',
    re.IGNORECASE,
)

DEFAULT_PROFILE: dict[str, str] = {
    'first_degree': '',
    'first_school': '',
    'second_degree': '',
    'second_school': '',
    'highest_degree': '',
    'school_tier': '',
    'major': '',
    'grad_year': '',
    'interview_round': '简历初筛',
    'interview_time': '',
    'source_channel': '手动/文本',
    'doc_url': '',
}

COMPLIANCE_ANALYTICS_NOTICE = '仅作客观生源结构与招聘进度盘点，不参与候选人排序或自动化决策。'

_SCHOOL_SUFFIX_RE = re.compile(
    r'([\u4e00-\u9fff]{2,18}?(?:大学|学院)|[A-Za-z][A-Za-z0-9\s,&.\-]{3,50}(?:University|Institute|College))',
    re.IGNORECASE,
)

_LOGIN_TITLE_RE = re.compile(
    r'登录|Sign\s*in|Log\s*in|飞书登录|腾讯文档登录|统一身份认证|权限不足|无权访问|需要登录|SSO',
    re.IGNORECASE,
)
_LOGIN_BODY_RE = re.compile(
    r'请登录后查看|登录后继续|扫码登录|立即登录|无权查看该文档|需要登录权限',
    re.IGNORECASE,
)


def _contains_985(text: str) -> bool:
    if not text:
        return False
    # Strip longer non-985 names sharing "电子科技大学" suffix before matching 985 set
    cleaned = text
    for prefix_school in _NON_985_UESTC_PREFIXES:
        cleaned = cleaned.replace(prefix_school, '')
    for name in UNIVERSITIES_985:
        if name in cleaned:
            return True
    return any(alias in cleaned for alias in _ALIASES_985)


def _contains_211(text: str) -> bool:
    if not text:
        return False
    return any(name in text for name in UNIVERSITIES_211)


def infer_school_tier(first_school: str = '', second_school: str = '', raw_text: str = '') -> str:
    """Infer school tier (985 / 211 / 海外院校 / 普通本科 / 其他 / '') deterministically."""
    school_combo = ' '.join(s.strip() for s in (second_school, first_school) if s and s.strip())
    full_combo = f'{school_combo} {raw_text or ""}'.strip()

    if _contains_985(school_combo) or _contains_985(raw_text):
        return '985'
    if re.search(r'(?<!非)(?<![\dA-Za-z])985(?![\dA-Za-z])', full_combo):
        return '985'

    if _contains_211(school_combo) or _contains_211(raw_text):
        return '211'
    if re.search(r'(?<!非)(?<![\dA-Za-z])211(?![\dA-Za-z])', full_combo):
        return '211'

    if _OVERSEAS_PATTERNS.search(school_combo) or (raw_text and _OVERSEAS_PATTERNS.search(raw_text)):
        return '海外院校'

    if school_combo:
        if any(k in school_combo for k in ('职业技术', '专科', '高职', '技师')):
            return '其他'
        if any(k in school_combo for k in ('大学', '学院')):
            return '普通本科'
        return '其他'

    if raw_text:
        if '双一流' in raw_text:
            return '双一流'
        if any(k in raw_text for k in ('普通本科', '双非')):
            return '普通本科'
    return ''


def _clean_school_candidate(raw: str) -> str:
    text = re.sub(r'^[\s:：\-—·•]+', '', (raw or '').strip())
    m = _SCHOOL_SUFFIX_RE.search(text)
    if m:
        candidate = m.group(1).strip()
        # Trim leading noise words before Chinese school names (e.g. "毕业于华南理工大学" -> "华南理工大学")
        candidate = re.sub(r'^(?:毕业于|就读于|本科毕业于|硕士毕业于|本科|硕士|博士|第一学历|第二学历|院校|学校|为)+', '', candidate)
        return candidate.strip()
    return text.split()[0][:30] if text else ''


def _normalize_datetime_str(raw: str) -> str:
    text = (raw or '').strip()
    if not text:
        return ''
    m = re.search(
        r'(\d{4})\s*[-/年.]\s*(\d{1,2})\s*[-/月.]\s*(\d{1,2})日?(?:\s*[T ]?\s*(\d{1,2})[:：](\d{2}))?',
        text,
    )
    if not m:
        return text[:32]
    year, month, day, hour, minute = m.groups()
    date_part = f'{int(year):04d}-{int(month):02d}-{int(day):02d}'
    if hour is not None and minute is not None:
        return f'{date_part} {int(hour):02d}:{int(minute):02d}'
    return date_part


def _normalize_interview_round(raw: str) -> str:
    text = (raw or '').strip()
    if not text:
        return ''
    if any(k in text for k in ('终面', 'HR面', 'hr面')):
        return '终面'
    if any(k in text for k in ('已发意向', '待入职', '意向')):
        return '已发意向'
    if any(k in text for k in ('二面', '复试')):
        return '二面'
    if any(k in text for k in ('一面', '初试')):
        return '一面'
    if '实习' in text:
        return '实习'
    if '暂不推进' in text:
        return '暂不推进'
    if any(k in text for k in ('初筛', '简历')):
        return '简历初筛'
    return text


def derive_highest_degree(first_degree: str = '', second_degree: str = '', current_highest: str = '') -> str:
    """Derive highest_degree consistently from first/second degrees when available."""
    sec = (second_degree or '').strip()
    fst = (first_degree or '').strip()
    if '博士' in sec:
        return '博士'
    if '硕士' in sec or '研究生' in sec:
        return '硕士'
    if current_highest.strip():
        return current_highest.strip()
    if fst in ('本科', '双学位') or '本科' in fst or '学士' in fst:
        return '本科'
    if '专科' in fst or '大专' in fst:
        return '专科'
    return fst or ''


def extract_profile_from_text(
    text: str,
    *,
    source_channel: str = '简历扫描',
    doc_url: str = '',
) -> dict[str, str]:
    """Deterministically extract education background, 985/211 tier, major, grad year, and interview schedule."""
    raw = (text or '').strip()
    profile = dict(DEFAULT_PROFILE)
    profile['source_channel'] = source_channel or '简历扫描'
    profile['doc_url'] = (doc_url or '').strip()

    if not raw:
        return profile

    first_degree = ''
    first_school = ''
    second_degree = ''
    second_school = ''
    highest_degree = ''
    major = ''
    grad_year = ''
    interview_round = ''
    interview_time = ''

    # 1. Explicit key-value labels
    m = re.search(r'第一学历(?:学位)?\s*[:：]\s*([^\n]+)', raw)
    if m:
        val = m.group(1).strip()
        if any(k in val for k in ('专科', '大专')):
            first_degree = '专科'
        elif '双学位' in val:
            first_degree = '双学位'
        elif any(k in val for k in ('本科', '学士')):
            first_degree = '本科'
        school = _clean_school_candidate(val)
        if school and not any(k in school for k in ('本科', '专科', '双学位')):
            first_school = school

    m = re.search(r'(?:第一学历院校|本科院校|本科学校|本科毕业院校)\s*[:：]\s*([^\n,;；|]+)', raw)
    if m:
        first_school = _clean_school_candidate(m.group(1)) or m.group(1).strip()
        if not first_degree:
            first_degree = '本科'

    m = re.search(r'第二学历(?:学位)?\s*[:：]\s*([^\n]+)', raw)
    if m:
        val = m.group(1).strip()
        if any(k in val for k in ('博士', 'PhD', 'phd')):
            second_degree = '博士'
        elif any(k in val for k in ('硕士', '研究生', 'MBA')):
            second_degree = '硕士'
        school = _clean_school_candidate(val)
        if school and not any(k in school for k in ('硕士', '博士', '研究生')):
            second_school = school

    m = re.search(r'(?:第二学历院校|硕士院校|研究生院校|博士院校|硕士毕业院校)\s*[:：]\s*([^\n,;；|]+)', raw)
    if m:
        second_school = _clean_school_candidate(m.group(1)) or m.group(1).strip()
        if not second_degree:
            second_degree = '博士' if '博士' in m.group(0) else '硕士'

    m = re.search(r'最高学历\s*[:：]\s*(博士|硕士|研究生|本科|专科|大专|其他)', raw)
    if m:
        val = m.group(1)
        highest_degree = '硕士' if val == '研究生' else ('专科' if val == '大专' else val)

    # 2. Line-by-line natural education scan for missing first/second info
    for line in raw.splitlines():
        clean_line = line.strip()
        if not clean_line:
            continue
        if not first_school and any(k in clean_line for k in ('本科', '学士', '大专', '专科', '双学位')):
            school = _clean_school_candidate(clean_line)
            if school and any(s in school for s in ('大学', '学院', 'University', 'Institute', 'College')):
                first_school = school
                if not first_degree:
                    if '双学位' in clean_line:
                        first_degree = '双学位'
                    elif any(k in clean_line for k in ('专科', '大专')):
                        first_degree = '专科'
                    else:
                        first_degree = '本科'
        if not second_school and any(k in clean_line for k in ('硕士', '研究生', '博士', 'PhD')):
            school = _clean_school_candidate(clean_line)
            if school and any(s in school for s in ('大学', '学院', 'University', 'Institute', 'College')):
                second_school = school
                if not second_degree:
                    second_degree = '博士' if ('博士' in clean_line or 'PhD' in clean_line) else '硕士'

    # 3. Generic school/degree labels if still missing
    if not first_degree and not second_degree:
        m = re.search(r'(?:^|\s)学历\s*[:：]\s*(博士|硕士|研究生|本科|专科|大专)', raw)
        if m:
            deg = m.group(1)
            if deg in ('博士',):
                second_degree = '博士'
            elif deg in ('硕士', '研究生'):
                second_degree = '硕士'
            elif deg == '本科':
                first_degree = '本科'
            else:
                first_degree = '专科'

    if not first_school and not second_school:
        m = re.search(r'(?:毕业院校|院校|学校)\s*[:：]\s*([^\n,;；|]+)', raw)
        if m:
            generic_school = _clean_school_candidate(m.group(1))
            if generic_school:
                if second_degree in ('硕士', '博士') or highest_degree in ('硕士', '博士'):
                    second_school = generic_school
                else:
                    first_school = generic_school
                    if not first_degree:
                        first_degree = '本科'

    if not first_degree and not second_degree:
        if '博士' in raw:
            second_degree = '博士'
        elif any(k in raw for k in ('硕士', '研究生')):
            second_degree = '硕士'
        elif '本科' in raw:
            first_degree = '本科'
        elif any(k in raw for k in ('专科', '大专')):
            first_degree = '专科'

    # 4. Major
    m = re.search(r'(?:所学)?专业\s*[:：]\s*([^\s,，。；;|/\n]{2,30})', raw)
    if m:
        major = m.group(1).strip()
    else:
        for line in raw.splitlines():
            edu_line = re.search(
                r'(?:大学|学院)\s+([\u4e00-\u9fffA-Za-z0-9·]{2,20})\s+(?:本科|硕士|博士|专科|学士)',
                line,
            )
            if edu_line:
                major = edu_line.group(1).strip()
                break

    # 5. Graduation year
    m = re.search(r'(?:毕业年份|毕业时间|届别)\s*[:：]\s*((?:19|20)\d{2})', raw)
    if m:
        grad_year = m.group(1)
    else:
        grad_matches = re.findall(r'((?:19|20)\d{2})\s*(?:届|年毕业)', raw)
        if grad_matches:
            grad_year = max(grad_matches)
        else:
            edu_years = re.findall(
                r'(?:19|20)\d{2}[.\-/年]\d{1,2}\s*[-~—至]+\s*((?:19|20)\d{2})',
                raw,
            )
            if edu_years:
                grad_year = max(edu_years)

    # 6. Interview round (avoid confusing "实习经历" in resume body with current hiring round)
    m = re.search(r'(?:面试阶段|面试轮次|当前进度|当前阶段|招聘阶段|轮次)\s*[:：]\s*([^\s,，。；;|/\n]{2,16})', raw)
    if m:
        interview_round = _normalize_interview_round(m.group(1))
    else:
        if re.search(r'终面|HR面', raw, re.IGNORECASE):
            interview_round = '终面'
        elif re.search(r'二面|复试', raw):
            interview_round = '二面'
        elif re.search(r'一面|初试', raw):
            interview_round = '一面'
        elif re.search(r'(?:当前状态|状态|阶段)\s*[:：]\s*实习|进入实习|拟实习', raw):
            interview_round = '实习'

    # 7. Interview time
    m = re.search(
        r'(?:面试时间|约面时间|面谈时间|时间)\s*[:：]\s*(\d{4}[-/年.]\d{1,2}[-/月.]\d{1,2}日?(?:\s*[T ]?\s*\d{1,2}[:：]\d{2})?)',
        raw,
    )
    if m:
        interview_time = _normalize_datetime_str(m.group(1))
    else:
        m = re.search(r'(20\d{2}[-/年.]\d{1,2}[-/月.]\d{1,2}日?\s+\d{1,2}[:：]\d{2})', raw)
        if m:
            interview_time = _normalize_datetime_str(m.group(1))

    resolved_highest = derive_highest_degree(first_degree, second_degree, highest_degree)
    school_tier = infer_school_tier(first_school, second_school, raw_text=raw)

    profile.update({
        'first_degree': first_degree,
        'first_school': first_school,
        'second_degree': second_degree,
        'second_school': second_school,
        'highest_degree': resolved_highest,
        'school_tier': school_tier,
        'major': major,
        'grad_year': grad_year,
        'interview_round': interview_round or '简历初筛',
        'interview_time': interview_time,
    })
    return profile


def extract_interview_meta_from_text(text: str) -> dict[str, str]:
    """Extract interviewer, interview_round, and interview_time from raw interview notes."""
    raw = (text or '').strip()
    interviewer = ''
    m = re.search(r'(?:主?面试官|评估人|记录人|interviewer)\s*[:：]\s*([^\s,，。；;|/\n]{2,30})', raw, re.IGNORECASE)
    if m:
        interviewer = m.group(1).strip()

    prof = extract_profile_from_text(raw)
    interview_round = prof['interview_round']
    if not re.search(r'(?:面试阶段|面试轮次|当前进度|当前阶段|招聘阶段|轮次)\s*[:：]', raw):
        if '终面' in raw or 'HR面' in raw:
            interview_round = '终面'
        elif '二面' in raw or '复试' in raw:
            interview_round = '二面'
        elif '一面' in raw or '初试' in raw:
            interview_round = '一面'
        elif '实习' in raw and any(k in raw for k in ('实习生', '转正', '实习阶段', '实习答辩')):
            interview_round = '实习'
    return {
        'interviewer': interviewer,
        'interview_round': interview_round,
        'interview_time': prof['interview_time'],
    }


def _is_forbidden_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return (
        not ip.is_global
        or ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_reserved
        or ip.is_multicast
        or ip.is_unspecified
    )


def _validate_public_url(url: str) -> str | None:
    """Return an error message if URL scheme or resolved IP violates SSRF guardrails, else None."""
    try:
        parsed = urlparse((url or '').strip())
    except ValueError:
        return '在线文档链接格式无效，请提供合法的 http:// 或 https:// 链接。'

    if parsed.scheme.lower() not in ('http', 'https'):
        return '仅支持 http:// 或 https:// 开头的公开在线文档链接。'

    host = (parsed.hostname or '').strip()
    if not host:
        return '在线文档链接缺少有效域名或主机地址。'

    if host.lower() in ('localhost', 'localhost.localdomain'):
        return '安全拦截：禁止抓取本机或内网地址（SSRF 防护）。'

    # Direct IP literal check
    try:
        literal_ip = ipaddress.ip_address(host.strip('[]'))
    except ValueError:
        literal_ip = None

    if literal_ip is not None:
        if _is_forbidden_ip(literal_ip):
            return '安全拦截：禁止抓取内网、回环或云元数据保留地址（SSRF 防护）。'
        return None

    port = parsed.port or (443 if parsed.scheme.lower() == 'https' else 80)
    try:
        addr_infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror:
        return '无法解析该在线文档域名，请检查链接或直接复制文档内容粘贴导入。'

    if not addr_infos:
        return '无法解析该在线文档域名，请检查链接或直接复制文档内容粘贴导入。'

    for info in addr_infos:
        sockaddr = info[4]
        if not sockaddr:
            continue
        ip_str = sockaddr[0].split('%')[0]
        try:
            ip_obj = ipaddress.ip_address(ip_str)
        except ValueError:
            return '域名解析结果无效，已拦截请求。'
        if _is_forbidden_ip(ip_obj):
            return '安全拦截：该链接域名解析到内网、回环或保留地址（SSRF 防护）。'

    return None


def _html_to_clean_text(raw_html: str) -> tuple[str, str]:
    title_match = re.search(r'<title[^>]*>(.*?)</title>', raw_html, re.IGNORECASE | re.DOTALL)
    title = ''
    if title_match:
        title = re.sub(r'\s+', ' ', html_lib.unescape(title_match.group(1))).strip()

    cleaned = re.sub(r'<!--.*?-->', ' ', raw_html, flags=re.DOTALL)
    cleaned = re.sub(
        r'<(script|style|noscript|svg|head)\b[^>]*>.*?</\1>',
        ' ',
        cleaned,
        flags=re.IGNORECASE | re.DOTALL,
    )
    cleaned = re.sub(r'<br\s*/?>', '\n', cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r'</(?:p|div|li|tr|h[1-6]|section|article|blockquote)>', '\n', cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r'<[^>]+>', ' ', cleaned)
    cleaned = html_lib.unescape(cleaned)
    lines = [re.sub(r'[ \t\r\f\v]+', ' ', line).strip() for line in cleaned.splitlines()]
    text = '\n'.join(line for line in lines if line)
    return title, text


async def fetch_online_doc_text(url: str) -> dict:
    """Safely fetch and clean text from a public HTTP/HTTPS document URL with SSRF and login-wall checks."""
    clean_url = (url or '').strip()
    err = _validate_public_url(clean_url)
    if err:
        return {'ok': False, 'error': err, 'text': '', 'title': ''}

    try:
        async with httpx.AsyncClient(timeout=10.0, follow_redirects=True) as client:
            response = await client.get(
                clean_url,
                headers={'User-Agent': 'VeriHire-DocFetcher/1.0'},
            )
    except httpx.TimeoutException:
        return {'ok': False, 'error': '抓取在线文档超时，请稍后重试或直接复制文档内容粘贴导入。', 'text': '', 'title': ''}
    except httpx.HTTPError as exc:
        return {'ok': False, 'error': f'抓取在线文档失败：{exc}', 'text': '', 'title': ''}

    # Validate final URL after redirects against SSRF as well
    final_url = str(getattr(response, 'url', clean_url) or clean_url)
    if final_url != clean_url:
        redirect_err = _validate_public_url(final_url)
        if redirect_err:
            return {'ok': False, 'error': redirect_err, 'text': '', 'title': ''}

    if response.status_code in (401, 403):
        return {
            'ok': False,
            'error': '该在线文档需要登录权限，请设为「互联网可查看」或直接复制文档内容粘贴导入。',
            'text': '',
            'title': '',
        }

    if response.status_code >= 400:
        return {
            'ok': False,
            'error': f'在线文档返回异常状态码（HTTP {response.status_code}），请检查链接是否可公开访问。',
            'text': '',
            'title': '',
        }

    content_type = response.headers.get('content-type', '').lower()
    raw_body = response.text or ''
    if 'text/plain' in content_type or 'text/markdown' in content_type:
        title = ''
        text = raw_body.strip()
    else:
        title, text = _html_to_clean_text(raw_body)

    if (_LOGIN_TITLE_RE.search(title) and len(text) < 500) or (
        _LOGIN_BODY_RE.search(text) and len(text) < 500
    ):
        return {
            'ok': False,
            'error': '该在线文档需要登录权限，请设为「互联网可查看」或直接复制文档内容粘贴导入。',
            'text': '',
            'title': title,
        }

    if not text:
        return {
            'ok': False,
            'error': '未能从该在线文档链接提取到有效文本内容，请确认文档为公开只读页面或直接粘贴内容。',
            'text': '',
            'title': title,
        }

    return {'ok': True, 'title': title, 'text': text, 'url': clean_url}


_HEADER_ALIASES: list[tuple[str, tuple[str, ...]]] = [
    ('first_school', ('第一学历院校', '本科院校', '本科学校', '第一院校', '本科毕业院校', 'firstschool')),
    ('first_degree', ('第一学历', '本科学历', 'firstdegree')),
    ('second_school', ('第二学历院校', '硕士院校', '研究生院校', '博士院校', '第二院校', '硕士毕业院校', 'secondschool')),
    ('second_degree', ('第二学历', '研究生学历', '硕士学历', '硕博学历', 'seconddegree')),
    ('highest_degree', ('最高学历', '学历', 'highestdegree', 'education', 'degree')),
    ('school_tier', ('院校层次', '院校标签', '学校层次', '学校类型', '985211', '985', '211', 'schooltier', 'tier')),
    ('interview_round', ('面试阶段', '当前进度', '当前阶段', '面试轮次', '招聘进度', '阶段', 'interviewround', 'round', 'stage')),
    ('interview_time', ('面试时间', '约面时间', 'interviewtime')),
    ('interview_notes', ('面试评价记录', '面试评价', '面试记录', '面试官评价', '面评', '面试备注', 'interviewnotes', 'notes')),
    ('interviewer', ('面试官姓名', '面试官', 'interviewer')),
    ('evidence_text', ('项目经历证据', '项目经历', '项目经验', '工作经历', '核心产出', '项目证据', '证据', 'evidencetext', 'evidence', 'experience')),
    ('claim_text', ('简历技能自述', '技能自述', '自述', '自我评价', '简历内容', '个人简介', 'claimtext', 'claim', 'skills')),
    ('job_title', ('应聘岗位', '申请岗位', '意向岗位', '岗位', '职位', 'jobtitle', 'job', 'position', 'role')),
    ('grad_year', ('毕业年份', '毕业时间', '届别', 'gradyear', 'graduationyear')),
    ('major', ('所学专业', '专业', 'major')),
    ('generic_school', ('毕业院校', '院校', '学校', 'school', 'university')),
    ('name', ('候选人姓名', '学生姓名', '姓名', '名字', '候选人', 'name', 'candidate')),
]


def _normalize_header(header: str) -> str:
    return re.sub(r'[\s_\-—/\\()（）【】\[\]:：]+', '', (header or '').strip()).lower()


def _map_headers(headers: list[str]) -> dict[int, str]:
    mapping: dict[int, str] = {}
    used_fields: set[str] = set()
    for idx, raw_header in enumerate(headers):
        norm = _normalize_header(raw_header)
        if not norm:
            continue
        matched_field = ''
        # Pass 1: exact normalized alias match
        for field, aliases in _HEADER_ALIASES:
            if field in used_fields:
                continue
            if norm in aliases:
                matched_field = field
                break
        # Pass 2: substring alias match (specific keys ordered earlier)
        if not matched_field:
            for field, aliases in _HEADER_ALIASES:
                if field in used_fields:
                    continue
                if any(alias in norm for alias in aliases if len(alias) >= 2):
                    matched_field = field
                    break
        if matched_field:
            mapping[idx] = matched_field
            used_fields.add(matched_field)
    return mapping


def _cell_to_str(value: object) -> str:
    if value is None:
        return ''
    if isinstance(value, datetime):
        if value.hour == 0 and value.minute == 0 and value.second == 0:
            return value.strftime('%Y-%m-%d')
        return value.strftime('%Y-%m-%d %H:%M')
    if isinstance(value, date):
        return value.strftime('%Y-%m-%d')
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def _decode_csv_bytes(content: bytes) -> str:
    for encoding in ('utf-8-sig', 'utf-8', 'gb18030', 'gbk'):
        try:
            return content.decode(encoding)
        except UnicodeDecodeError:
            continue
    return content.decode('utf-8', errors='replace')


def parse_excel_or_csv_roster(filename: str, content: bytes) -> list[dict[str, str]]:
    """Parse up to 500 rows from .xlsx or .csv student/candidate roster with fuzzy HR header matching."""
    lower_name = (filename or '').lower()
    raw_rows: list[list[str]] = []

    if lower_name.endswith('.xlsx'):
        try:
            wb = load_workbook(io.BytesIO(content), data_only=True, read_only=True)
            ws = wb.active
            for row in ws.iter_rows(values_only=True):
                raw_rows.append([_cell_to_str(cell) for cell in row])
            wb.close()
        except Exception as exc:
            raise ValueError(f'无法解析 Excel (.xlsx) 文件：{exc}') from exc
    elif lower_name.endswith('.csv'):
        text = _decode_csv_bytes(content)
        reader = csv.reader(io.StringIO(text))
        for row in reader:
            raw_rows.append([cell.strip() for cell in row])
    else:
        raise ValueError('仅支持导入 .xlsx 或 .csv 格式的候选人台账文件')

    # Find the first non-empty row as header
    header_idx = -1
    for i, row in enumerate(raw_rows):
        if any(cell for cell in row):
            header_idx = i
            break
    if header_idx == -1:
        return []

    col_map = _map_headers(raw_rows[header_idx])
    results: list[dict[str, str]] = []
    for row in raw_rows[header_idx + 1:]:
        if not any(cell for cell in row):
            continue
        record: dict[str, str] = {
            'name': '',
            'job_title': '',
            'first_degree': '',
            'first_school': '',
            'second_degree': '',
            'second_school': '',
            'highest_degree': '',
            'school_tier': '',
            'major': '',
            'grad_year': '',
            'interview_round': '',
            'interview_time': '',
            'claim_text': '',
            'evidence_text': '',
            'interviewer': '',
            'interview_notes': '',
        }
        generic_school = ''
        for idx, field in col_map.items():
            val = row[idx] if idx < len(row) else ''
            if field == 'generic_school':
                generic_school = val
            else:
                record[field] = val

        # Normalize degree/school fields cleanly
        if record['interview_time']:
            record['interview_time'] = _normalize_datetime_str(record['interview_time'])
        if record['interview_round']:
            record['interview_round'] = _normalize_interview_round(record['interview_round'])
        else:
            record['interview_round'] = '简历初筛'

        if record['highest_degree'] == '研究生':
            record['highest_degree'] = '硕士'
        elif record['highest_degree'] == '大专':
            record['highest_degree'] = '专科'

        if generic_school:
            if (record['second_degree'] in ('硕士', '博士') or record['highest_degree'] in ('硕士', '博士')) and not record['second_school']:
                record['second_school'] = generic_school
            elif not record['first_school']:
                record['first_school'] = generic_school

        if not record['first_degree'] and record['first_school']:
            record['first_degree'] = '本科'
        if not record['second_degree'] and record['second_school']:
            record['second_degree'] = '博士' if '博士' in record['highest_degree'] else '硕士'

        record['highest_degree'] = derive_highest_degree(
            record['first_degree'],
            record['second_degree'],
            record['highest_degree'],
        )
        if not record['school_tier']:
            record['school_tier'] = infer_school_tier(
                record['first_school'],
                record['second_school'],
                raw_text=f'{record["claim_text"]} {record["evidence_text"]}',
            )

        results.append(record)
        if len(results) >= 500:
            break

    return results


def _stat(count: int, total: int) -> dict[str, float | int]:
    pct = round((count * 100.0) / total, 1) if total > 0 else 0.0
    return {'count': count, 'pct': pct}


def compute_hr_analytics(candidates: list[dict], jobs: list[dict]) -> dict:
    """Compute objective candidate education, 985/211 school tier, and interview funnel statistics."""
    total = len(candidates)

    edu_counts = {'bachelor': 0, 'master': 0, 'doctor': 0, 'other': 0}
    tier_counts = {'985': 0, '211_only': 0, 'overseas': 0, 'other': 0}
    round_counts = {'简历初筛': 0, '一面': 0, '二面': 0, '终面': 0, '实习': 0}
    passed_count = 0

    job_totals: dict[str, int] = {j['id']: 0 for j in jobs}
    job_passed: dict[str, int] = {j['id']: 0 for j in jobs}

    for cand in candidates:
        prof = cand.get('profile') or {}
        highest = (prof.get('highest_degree') or '').strip()
        second_deg = (prof.get('second_degree') or '').strip()
        first_deg = (prof.get('first_degree') or '').strip()

        if highest == '博士' or '博士' in second_deg:
            edu_counts['doctor'] += 1
        elif highest == '硕士' or '硕士' in second_deg or '研究生' in second_deg:
            edu_counts['master'] += 1
        elif highest == '本科' or first_deg in ('本科', '双学位'):
            edu_counts['bachelor'] += 1
        else:
            edu_counts['other'] += 1

        tier = (prof.get('school_tier') or '').strip()
        if tier == '985':
            tier_counts['985'] += 1
        elif tier == '211':
            tier_counts['211_only'] += 1
        elif tier == '海外院校':
            tier_counts['overseas'] += 1
        else:
            tier_counts['other'] += 1

        rnd = (prof.get('interview_round') or '').strip() or '简历初筛'
        if rnd in round_counts:
            round_counts[rnd] += 1

        is_passed = cand.get('human_decision') == 'passed'
        if is_passed:
            passed_count += 1

        jid = cand.get('job_id', '')
        if jid in job_totals:
            job_totals[jid] += 1
            if is_passed:
                job_passed[jid] += 1

    postgrad_count = edu_counts['master'] + edu_counts['doctor']
    tier_985_211_count = tier_counts['985'] + tier_counts['211_only']

    result = {
        'total_candidates': total,
        'education': {
            '本科': _stat(edu_counts['bachelor'], total),
            '硕士': _stat(edu_counts['master'], total),
            '博士': _stat(edu_counts['doctor'], total),
            '研究生合计（硕+博）': _stat(postgrad_count, total),
            '专科/其他': _stat(edu_counts['other'], total),
        },
        'school_tiers': {
            '985': _stat(tier_counts['985'], total),
            '211（不含985）': _stat(tier_counts['211_only'], total),
            '985/211 合计': _stat(tier_985_211_count, total),
            '海外院校': _stat(tier_counts['overseas'], total),
            '其他/未标注': _stat(tier_counts['other'], total),
        },
        'funnel': {
            '简历初筛': _stat(round_counts['简历初筛'], total),
            '一面': _stat(round_counts['一面'], total),
            '二面': _stat(round_counts['二面'], total),
            '终面': _stat(round_counts['终面'], total),
            '实习': _stat(round_counts['实习'], total),
            '已通过面试': _stat(passed_count, total),
        },
        'by_job': [
            {
                'job_id': j['id'],
                'title': j['title'],
                'total': job_totals.get(j['id'], 0),
                'passed': job_passed.get(j['id'], 0),
            }
            for j in jobs
        ],
        'compliance_notice': COMPLIANCE_ANALYTICS_NOTICE,
    }
    assert_no_automation_signals(result)
    return result


def _display_width(text: str) -> int:
    width = 0
    for ch in text:
        width += 2 if ord(ch) > 127 else 1
    return width


def _auto_fit_columns(ws, *, min_width: int = 12, max_width: int = 44) -> None:
    for col_idx in range(1, ws.max_column + 1):
        max_len = min_width
        for row_idx in range(1, ws.max_row + 1):
            val = ws.cell(row=row_idx, column=col_idx).value
            if val is None:
                continue
            longest_line = max((_display_width(line) for line in str(val).splitlines()), default=0)
            if longest_line + 4 > max_len:
                max_len = min(longest_line + 4, max_width)
        ws.column_dimensions[get_column_letter(col_idx)].width = max_len


def build_excel_workbook_bytes(candidates: list[dict], jobs: list[dict], analytics: dict) -> bytes:
    """Build a styled two-sheet .xlsx workbook containing candidate archive and recruitment analytics."""
    wb = Workbook()

    header_fill = PatternFill(fill_type='solid', fgColor='1F4E78')
    header_font = Font(color='FFFFFF', bold=True, size=11)
    section_fill = PatternFill(fill_type='solid', fgColor='D9E1F2')
    section_font = Font(color='1F4E78', bold=True, size=11)
    thin_side = Side(style='thin', color='D0D7DE')
    cell_border = Border(left=thin_side, right=thin_side, top=thin_side, bottom=thin_side)

    # Sheet 1: 候选人档案总表
    ws1 = wb.active
    ws1.title = '候选人档案总表'
    ws1.freeze_panes = 'A2'

    headers = [
        '姓名', '岗位', '第一学历', '第一学历院校', '第二学历', '第二学历院校',
        '最高学历', '院校标签(985/211)', '当前面试阶段', '面试时间',
        '有证据数', '待核实数', '未覆盖数', '额外优势',
        '面试官', '四维面试摘要', '人工决定', '决定理由',
        '学习计划状态', '来源渠道', '更新时间',
    ]
    ws1.append(headers)
    for col_idx in range(1, len(headers) + 1):
        cell = ws1.cell(row=1, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)
        cell.border = cell_border
    ws1.row_dimensions[1].height = 26

    job_map = {j['id']: j['title'] for j in jobs}
    decision_labels = {'pending': '待人工判断', 'passed': '已确认通过面试', 'not_proceeding': '暂不推进'}

    for cand in candidates:
        prof = cand.get('profile') or {}
        review_counts = (cand.get('review') or {}).get('counts') or {}
        selected_bonus = [item['label'] for item in cand.get('bonus_strengths', []) if item.get('selected')]
        interview = cand.get('interview') or {}
        plan = cand.get('learning_plan') or {}

        if interview:
            iv_summary = ' | '.join(
                f'{k}: {interview.get(field)}'
                for k, field in (
                    ('表达', 'expression_logic'),
                    ('项目', 'project_thinking'),
                    ('框架', 'framework_usage'),
                    ('基础', 'fundamentals'),
                )
                if interview.get(field)
            ) or '已建档（待补充维度）'
        else:
            iv_summary = '未填写'

        if plan and plan.get('items'):
            plan_status = '已人工审核生效' if plan.get('status') == 'approved' else '草稿（待人工审核）'
        else:
            plan_status = '未生成'

        row_values = [
            cand.get('name', ''),
            job_map.get(cand.get('job_id', ''), cand.get('job_id', '')),
            prof.get('first_degree', ''),
            prof.get('first_school', ''),
            prof.get('second_degree', ''),
            prof.get('second_school', ''),
            prof.get('highest_degree', ''),
            prof.get('school_tier', ''),
            prof.get('interview_round', ''),
            prof.get('interview_time', ''),
            int(review_counts.get('evidenced', 0)),
            int(review_counts.get('claim_only', 0)),
            int(review_counts.get('missing', 0)),
            '、'.join(selected_bonus) if selected_bonus else '未勾选',
            interview.get('interviewer', '') or '未填写',
            iv_summary,
            decision_labels.get(cand.get('human_decision', 'pending'), cand.get('human_decision', '')),
            cand.get('decision_reason', '') or '',
            plan_status,
            prof.get('source_channel', ''),
            cand.get('updated_at', ''),
        ]
        ws1.append(row_values)
        row_num = ws1.max_row
        for col_idx in range(1, len(row_values) + 1):
            c = ws1.cell(row=row_num, column=col_idx)
            c.alignment = Alignment(vertical='center', wrap_text=True)
            c.border = cell_border

    _auto_fit_columns(ws1)

    # Sheet 2: 招聘统计汇总
    ws2 = wb.create_sheet(title='招聘统计汇总')
    ws2.append(['明鉴智聘 VeriHire · 客观生源结构与招聘进度盘点'])
    ws2.cell(row=1, column=1).font = Font(color='1F4E78', bold=True, size=13)
    ws2.append(['合规声明', analytics.get('compliance_notice', COMPLIANCE_ANALYTICS_NOTICE)])
    ws2.append(['候选人总计', analytics.get('total_candidates', len(candidates))])
    ws2.append([])

    def _write_stat_section(title: str, col_label: str, stats_dict: dict) -> None:
        ws2.append([title])
        sec_row = ws2.max_row
        for col in range(1, 4):
            sc = ws2.cell(row=sec_row, column=col)
            sc.fill = section_fill
            sc.font = section_font
            sc.border = cell_border

        ws2.append([col_label, '人数', '占比(%)'])
        hdr_row = ws2.max_row
        for col in range(1, 4):
            hc = ws2.cell(row=hdr_row, column=col)
            hc.fill = header_fill
            hc.font = header_font
            hc.alignment = Alignment(horizontal='center', vertical='center')
            hc.border = cell_border

        for label, item in stats_dict.items():
            ws2.append([label, item.get('count', 0), item.get('pct', 0.0)])
            r = ws2.max_row
            for col in range(1, 4):
                dc = ws2.cell(row=r, column=col)
                dc.border = cell_border
                dc.alignment = Alignment(horizontal='left' if col == 1 else 'center', vertical='center')
        ws2.append([])

    _write_stat_section('一、院校层次（985 / 211）占比统计', '院校标签', analytics.get('school_tiers', {}))
    _write_stat_section('二、学历结构（本科 / 研究生）占比统计', '学历类别', analytics.get('education', {}))
    _write_stat_section('三、面试阶段与进度占比统计', '当前阶段', analytics.get('funnel', {}))

    ws2.append(['四、按岗位分布统计'])
    sec_row = ws2.max_row
    for col in range(1, 4):
        sc = ws2.cell(row=sec_row, column=col)
        sc.fill = section_fill
        sc.font = section_font
        sc.border = cell_border
    ws2.append(['岗位名称', '候选人数', '已通过面试人数'])
    hdr_row = ws2.max_row
    for col in range(1, 4):
        hc = ws2.cell(row=hdr_row, column=col)
        hc.fill = header_fill
        hc.font = header_font
        hc.alignment = Alignment(horizontal='center', vertical='center')
        hc.border = cell_border
    for job_row in analytics.get('by_job', []):
        ws2.append([job_row.get('title', ''), job_row.get('total', 0), job_row.get('passed', 0)])
        r = ws2.max_row
        for col in range(1, 4):
            dc = ws2.cell(row=r, column=col)
            dc.border = cell_border
            dc.alignment = Alignment(horizontal='left' if col == 1 else 'center', vertical='center')

    _auto_fit_columns(ws2, min_width=16, max_width=52)

    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


SAMPLE_ROSTER_ROWS: list[dict[str, str]] = [
    {
        'name': '张予宁（演示）',
        'job_title': 'Python 后端研发工程师',
        'first_degree': '本科',
        'first_school': '哈尔滨工业大学',
        'second_degree': '硕士',
        'second_school': '清华大学',
        'highest_degree': '硕士',
        'school_tier': '985',
        'major': '计算机科学与技术',
        'grad_year': '2026',
        'interview_round': '二面',
        'interview_time': '2026-12-18 14:30',
        'claim_text': '熟悉 Python、FastAPI、SQL、Docker 与单元测试，具备高并发服务端开发经验。',
        'evidence_text': '使用 Python 与 FastAPI 重构交易查询接口，编写 SQL 索引优化脚本，配合 Docker 部署并补充 40+ 单元测试用例，P95 延迟降低 38%。',
        'interviewer': '王敏（架构师）',
        'interview_notes': '逻辑严谨，FastAPI 异步与 SQL 排查实战扎实，已进二面。',
    },
    {
        'name': '陆知行（演示）',
        'job_title': '数据分析师（商业增长）',
        'first_degree': '本科',
        'first_school': '中山大学',
        'second_degree': '',
        'second_school': '',
        'highest_degree': '本科',
        'school_tier': '985',
        'major': '统计学',
        'grad_year': '2026',
        'interview_round': '实习',
        'interview_time': '2026-12-15 10:00',
        'claim_text': '精通 SQL、Python、指标口径拆解与 A/B 实验设计。',
        'evidence_text': '负责增长团队指标口径统一，搭建 SQL 留存宽表并主导 3 次定价 A/B 实验，用 Python 输出自动化复盘看板。',
        'interviewer': '陈涛（数据总监）',
        'interview_notes': '实操成熟，指标口径和实验归因思路清楚，当前已在实习阶段。',
    },
    {
        'name': '许嘉禾（演示）',
        'job_title': 'AI 应用与工作流工程师',
        'first_degree': '本科',
        'first_school': '北京邮电大学',
        'second_degree': '硕士',
        'second_school': '香港科技大学',
        'highest_degree': '硕士',
        'school_tier': '海外院校',
        'major': '人工智能',
        'grad_year': '2026',
        'interview_round': '终面',
        'interview_time': '2026-12-19 16:00',
        'claim_text': '熟悉 Python、MCP、Prompt 设计与评估测试，了解 Git 协作。',
        'evidence_text': '基于 Python 与 MCP 实现多工具只读检索插件，建立 120 条基准评估测试集，Prompt 命中率提升 24%，Git 主导开源模板。',
        'interviewer': '李伟（AI 负责人）',
        'interview_notes': '对 MCP 与规则兜底理解深入，已进入终面环节。',
    },
    {
        'name': '周亦舒（演示）',
        'job_title': 'Python 后端研发工程师',
        'first_degree': '本科',
        'first_school': '苏州大学',
        'second_degree': '',
        'second_school': '',
        'highest_degree': '本科',
        'school_tier': '211',
        'major': '软件工程',
        'grad_year': '2026',
        'interview_round': '一面',
        'interview_time': '2026-12-17 15:00',
        'claim_text': '熟悉 Python、FastAPI、SQL 与 Docker，参加过后台开发。',
        'evidence_text': '用 Python 与 SQL 完成校园活动报名后台查询，容器部署了解 Docker 基础操作。',
        'interviewer': '',
        'interview_notes': '',
    },
    {
        'name': '顾言（演示）',
        'job_title': '数据分析师（商业增长）',
        'first_degree': '本科',
        'first_school': '华南师范大学',
        'second_degree': '博士',
        'second_school': '南京大学',
        'highest_degree': '博士',
        'school_tier': '985',
        'major': '应用数学',
        'grad_year': '2026',
        'interview_round': '一面',
        'interview_time': '2026-12-18 10:30',
        'claim_text': '具备深厚 SQL、Python 与因果实验设计功底。',
        'evidence_text': '发表 2 篇因果推断与实验设计方法论文，使用 Python 处理百万级行为日志与 SQL 清洗数据。',
        'interviewer': '',
        'interview_notes': '',
    },
    {
        'name': '林晚晴（演示）',
        'job_title': 'Python 后端研发工程师',
        'first_degree': '本科',
        'first_school': '杭州电子科技大学',
        'second_degree': '',
        'second_school': '',
        'highest_degree': '本科',
        'school_tier': '普通本科',
        'major': '网络工程',
        'grad_year': '2026',
        'interview_round': '简历初筛',
        'interview_time': '',
        'claim_text': '熟悉 Python、FastAPI 与 SQL，做过课程接口项目。',
        'evidence_text': '基于 Python 完成课程图书借阅查询服务，设计 5 张 SQL 业务表。',
        'interviewer': '',
        'interview_notes': '',
    },
]


def build_excel_template_bytes() -> bytes:
    """Build a ready-to-fill standard Excel roster template (.xlsx) with 2 illustrative rows."""
    wb = Workbook()
    ws = wb.active
    ws.title = '学生台账模板'
    headers = [
        '姓名', '应聘岗位', '第一学历', '第一学历院校', '第二学历', '第二学历院校',
        '院校标签', '专业', '毕业年份', '面试阶段', '面试时间',
        '简历/技能自述', '项目经历与产出证据', '面试官', '面试评价',
    ]
    ws.append(headers)
    header_fill = PatternFill(start_color='155EEF', end_color='155EEF', fill_type='solid')
    header_font = Font(color='FFFFFF', bold=True, size=11)
    for col_idx in range(1, len(headers) + 1):
        c = ws.cell(row=1, column=col_idx)
        c.fill = header_fill
        c.font = header_font
        c.alignment = Alignment(horizontal='center', vertical='center')
    ws.freeze_panes = 'A2'

    for row in SAMPLE_ROSTER_ROWS[:2]:
        ws.append([
            row['name'].replace('（演示）', ''),
            row['job_title'],
            row['first_degree'],
            row['first_school'],
            row['second_degree'],
            row['second_school'],
            row['school_tier'],
            row['major'],
            row['grad_year'],
            row['interview_round'],
            row['interview_time'],
            row['claim_text'],
            row['evidence_text'],
            row['interviewer'],
            row['interview_notes'],
        ])
    _auto_fit_columns(ws, min_width=14, max_width=40)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
