"""Resume file & raw-text scanner: extract text, infer candidate name, split claim vs evidence, match job, and draft interview notes."""
from __future__ import annotations

import io
from pathlib import Path
import re
import xml.etree.ElementTree as ET
import zipfile

from .deliberation import assert_no_automation_signals
from .hiring_workspace import skill_matches_text
from .mineru_ocr import extract_with_mineru

IMAGE_EXTENSIONS = ('.png', '.jpg', '.jpeg', '.webp')
SCANNED_PDF_MIN_CHARS = 30

EVIDENCE_HEADINGS = (
    '项目经历', '项目经验', '工作经历', '工作经验', '实习经历', '实习经验',
    '代表项目', '核心产出', '作品', '周报', '业绩', '成果', '工程实践',
    'projects', 'experience', 'work history', 'portfolio',
)
CLAIM_HEADINGS = (
    '自我评价', '个人简介', '个人总结', '专业技能', '技能清单', '核心技能',
    '教育背景', '求职意向', '个人优势', 'summary', 'skills', 'about me', 'profile',
)
EVIDENCE_LINE_CUES = re.compile(
    r'(?:项目|周报|上线|落地|优化|重构|搭建|设计并实现|开发了|编写了|压测|提升|降低|减少|完成|负责.{0,8}(?:系统|平台|服务|模块|看板|脚本|接口)|github|gitlab|pr\s*#|\d+%|\d+\s*(?:万|千|ms|秒|天|小时|人))',
    re.IGNORECASE,
)


def extract_text_from_file(filename: str, content: bytes) -> str:
    ext = Path(filename or '').suffix.lower()
    if ext in ('', '.txt', '.md', '.markdown', '.csv', '.json'):
        for encoding in ('utf-8', 'utf-8-sig', 'gb18030', 'gbk'):
            try:
                return content.decode(encoding)
            except UnicodeDecodeError:
                continue
        return content.decode('utf-8', errors='replace')

    if ext == '.docx':
        try:
            with zipfile.ZipFile(io.BytesIO(content)) as zf:
                xml_bytes = zf.read('word/document.xml')
            root = ET.fromstring(xml_bytes)
            paragraphs = []
            for p in root.iter():
                if p.tag.endswith('}p'):
                    texts = [t.text for t in p.iter() if t.tag.endswith('}t') and t.text]
                    line = ''.join(texts).strip()
                    if line:
                        paragraphs.append(line)
            return '\n'.join(paragraphs)
        except Exception as exc:
            raise ValueError(f'无法解析 Word (.docx) 简历文件：{exc}') from exc

    if ext in IMAGE_EXTENSIONS:
        ocr = extract_with_mineru(filename, content)
        ocr_text = (ocr.get('text') or '').strip()
        if ocr_text:
            return ocr_text
        warning = (ocr.get('warning') or '').strip()
        if not warning:
            warning = '尚未配置 MinerU OCR 服务（MINERU_API_URL），请配置 MINERU_API_URL 或改传文本 PDF / Word (.docx) 简历。'
        return f'检测到图片简历（{Path(filename).name or "图片文件"}），暂无法自动识别：{warning}'

    if ext == '.pdf':
        try:
            from pypdf import PdfReader
            reader = PdfReader(io.BytesIO(content))
            pages = [(page.extract_text() or '').strip() for page in reader.pages]
            text = '\n'.join(p for p in pages if p).strip()
        except ValueError:
            raise
        except Exception as exc:
            raise ValueError(f'无法解析 PDF 简历文件：{exc}') from exc
        if len(''.join(text.split())) >= SCANNED_PDF_MIN_CHARS:
            return text

        ocr = extract_with_mineru(filename, content)
        ocr_text = (ocr.get('text') or '').strip()
        if ocr_text:
            return ocr_text

        if ocr.get('engine') == 'unconfigured':
            notice = (
                '检测到疑似扫描件 PDF，尚未配置 MinerU OCR 服务（MINERU_API_URL），暂无法自动识别扫描件内容；'
                '请配置 MINERU_API_URL、安装本机 mineru / magic-pdf CLI，或改传文本 PDF / Word (.docx) 简历。'
            )
        else:
            detail = (ocr.get('warning') or 'MinerU OCR 未返回有效文本').strip()
            notice = f'检测到疑似扫描件 PDF，已尝试 MinerU OCR 但未能提取有效文本：{detail}'
        return f'{text}\n{notice}' if text else notice

    raise ValueError(f'暂不支持 {ext} 格式，请上传 PDF、图片（PNG/JPG/JPEG/WEBP）、Word (.docx)、TXT 或 Markdown (.md) 简历')


def infer_candidate_name(raw_text: str, filename: str = '') -> str:
    # 1. Explicit label like "姓名：张三" or "Name: Alice"
    m = re.search(r'(?:姓名|候选人|名字|name)\s*[:：]\s*([^\s,，。；;|/]{2,20})', raw_text, re.IGNORECASE)
    if m:
        return m.group(1).strip()

    # 2. First clean line that looks like a Chinese or English name
    for line in raw_text.splitlines()[:8]:
        clean = re.sub(r'^[#*\-\s]+', '', line).strip()
        if not clean or len(clean) > 24:
            continue
        if any(k in clean for k in ('简历', '求职', '岗位', '电话', '邮箱', '手机', '@', 'http', '学历', '经验')):
            continue
        if re.fullmatch(r'[\u4e00-\u9fff]{2,4}', clean) or re.fullmatch(r'[A-Za-z][A-Za-z .\-]{1,22}', clean):
            return clean

    # 3. Fallback to filename stem
    stem = Path(filename).stem.strip() if filename else ''
    if stem:
        stem = re.sub(r'(?:的)?(?:个人)?简历|resume|cv|[-_]+', ' ', stem, flags=re.IGNORECASE).strip()
        if stem:
            return stem[:24]
    return '待命名候选人'


def split_resume_sections(raw_text: str) -> tuple[str, str]:
    """Deterministically separate self-claims from verifiable project/work evidence."""
    lines = [part.strip() for line in raw_text.splitlines()
             for part in re.findall(r'[^。！？；]+[。！？；]?', line) if part.strip()]
    claim_lines: list[str] = []
    evidence_lines: list[str] = []
    mode = 'auto'

    for line in lines:
        normalized = re.sub(r'^[#*\-•\d.\s]+', '', line).strip()
        lower = normalized.lower()
        is_short_heading = len(normalized) <= 22 and not re.search(r'[:：].+|[。！？；]', normalized)

        if is_short_heading and any(h in lower for h in EVIDENCE_HEADINGS):
            mode = 'evidence'
            continue
        if is_short_heading and any(h in lower for h in CLAIM_HEADINGS):
            mode = 'claim'
            continue

        if mode == 'evidence':
            evidence_lines.append(line)
        elif mode == 'claim':
            claim_lines.append(line)
        else:
            if EVIDENCE_LINE_CUES.search(line):
                evidence_lines.append(line)
            else:
                claim_lines.append(line)

    # Guarantee neither side loses the full text if a resume has no clear headings
    if not claim_lines and evidence_lines:
        claim_lines = evidence_lines[:2]
    return '\n'.join(claim_lines).strip(), '\n'.join(evidence_lines).strip()


def suggest_best_job_id(raw_text: str, jobs: list[dict], fallback_job_id: str | None = None) -> str:
    if not jobs:
        raise ValueError('请先创建至少一个招聘岗位')
    if fallback_job_id and any(j['id'] == fallback_job_id for j in jobs):
        return fallback_job_id
    lower = raw_text.lower()
    best_id = jobs[0]['id']
    best_hits = -1
    for job in jobs:
        hits = sum(1 for skill in job.get('required_skills', []) if skill and skill_matches_text(raw_text, skill))
        if job.get('title') and job['title'][:4].lower() in lower:
            hits += 1
        if hits > best_hits:
            best_hits = hits
            best_id = job['id']
    return best_id


def scan_resume_text(raw_text: str, *, jobs: list[dict], filename: str = '', preferred_job_id: str | None = None, preferred_name: str | None = None) -> dict:
    clean = (raw_text or '').strip()
    if not clean:
        raise ValueError('简历内容为空，请上传有效文件或粘贴简历文本')
    assert_no_automation_signals({'raw_text': clean})
    name = (preferred_name or '').strip() or infer_candidate_name(clean, filename)
    claim_text, evidence_text = split_resume_sections(clean)
    job_id = suggest_best_job_id(clean, jobs, preferred_job_id)
    return {
        'name': name,
        'job_id': job_id,
        'claim_text': claim_text,
        'evidence_text': evidence_text,
        'char_count': len(clean),
    }


def draft_interview_from_notes(*, raw_notes: str, review: dict | None, interviewer: str = '') -> dict:
    """Turn a short free-form interview memo into structured T2 4-dimension fields (no hiring conclusion)."""
    notes = (raw_notes or '').strip()
    assert_no_automation_signals({'raw_notes': notes, 'interviewer': interviewer})
    sentences = [s.strip() for s in re.findall(r'[^。！？；\n\r]+[。！？；]?', notes) if s.strip()]

    def pick(keywords: tuple[str, ...], default_text: str) -> str:
        matched = [s for s in sentences if any(k in s for k in keywords)]
        return ' '.join(matched) if matched else default_text

    evidenced = [i['skill'] for i in (review or {}).get('items', []) if i.get('status_code') == 'evidenced']
    to_verify = [i['skill'] for i in (review or {}).get('items', []) if i.get('status_code') != 'evidenced']

    return {
        'interviewer': interviewer.strip() or 'HR / 面试官',
        'expression_logic': pick(('表达', '沟通', '逻辑', '条理', '清晰', '回答', '阐述'), sentences[0] if sentences else '待补充面试表达观察。'),
        'project_thinking': pick(('项目', '架构', '思路', '方案', '拆解', '主导', '负责', '难点', '复盘'), ' '.join(sentences[:2]) if sentences else '待补充项目思路记录。'),
        'framework_usage': pick(('框架', '工具', 'SQL', 'Python', 'FastAPI', 'Docker', 'Go', '脚本', '代码', '实操'), f'简历已有项目证据技能：{", ".join(evidenced) or "暂无"}；现场实操待补充。'),
        'fundamentals': pick(('基础', '原理', '底层', '数据结构', '网络', '口径', '严谨', '边界'), '待补充基础功底观察。'),
        'risk_or_gap_notes': pick(('缺口', '不足', '薄弱', '补强', '没做过', '较少', '建议', '风险', '学习'), f'待关注或入职后核实技能：{", ".join(to_verify) or "无明显缺口"}。'),
    }
