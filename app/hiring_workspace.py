"""SQLite-backed HR hiring & capability workspace with strict human-in-the-loop compliance."""
from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sqlite3
from typing import Literal
import uuid

from pydantic import BaseModel, ConfigDict, Field, StrictBool

from .deliberation import assert_no_automation_signals
from .hr_archive import DEFAULT_PROFILE, derive_highest_degree, infer_school_tier

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB_PATH = ROOT / 'data' / 'hiring_workspace.db'

Stage = Literal['resume_review', 'interview', 'decision', 'learning_plan', 'archived']
HumanDecision = Literal['pending', 'passed', 'not_proceeding']

LOW_INFO_PATTERNS = (
    r'(?:熟练|精通|掌握|熟悉|了解)[^。！？；\n]{0,12}(?:等|相关技术|开发|应用)',
    r'负责(?:核心|主要|相关)(?:模块|功能|开发|工作)',
)


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def db_path() -> Path:
    env_path = os.environ.get('HIRING_DB_PATH', '').strip()
    path = Path(env_path) if env_path else DEFAULT_DB_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(db_path())
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA foreign_keys = ON')
    conn.execute('PRAGMA journal_mode = WAL')
    return conn


def init_db() -> None:
    with connect() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS jobs (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                department TEXT NOT NULL DEFAULT '',
                industry TEXT NOT NULL DEFAULT 'tech-computer',
                required_skills_json TEXT NOT NULL,
                jd_text TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS candidates (
                id TEXT PRIMARY KEY,
                job_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
                name TEXT NOT NULL,
                stage TEXT NOT NULL DEFAULT 'resume_review',
                claim_text TEXT NOT NULL DEFAULT '',
                evidence_text TEXT NOT NULL DEFAULT '',
                review_json TEXT,
                interview_json TEXT,
                human_decision TEXT NOT NULL DEFAULT 'pending',
                decision_reason TEXT NOT NULL DEFAULT '',
                decision_by TEXT NOT NULL DEFAULT '',
                decision_at TEXT,
                learning_plan_json TEXT,
                profile_json TEXT,
                audit_log_json TEXT NOT NULL DEFAULT '[]',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            """
        )
        columns = {row['name'] for row in conn.execute('PRAGMA table_info(candidates)')}
        if 'bonus_strengths_json' not in columns:
            conn.execute("ALTER TABLE candidates ADD COLUMN bonus_strengths_json TEXT NOT NULL DEFAULT '[]'")
        if 'profile_json' not in columns:
            conn.execute('ALTER TABLE candidates ADD COLUMN profile_json TEXT')
        existing = conn.execute('SELECT COUNT(*) AS c FROM jobs').fetchone()['c']
        if existing == 0:
            _seed_default_data(conn)
        else:
            demo_profiles = {
                'cand-demo-01': _normalize_profile({
                    'first_degree': '本科', 'first_school': '华南理工大学',
                    'second_degree': '硕士', 'second_school': '中山大学',
                    'highest_degree': '硕士', 'school_tier': '985',
                    'major': '数据科学', 'grad_year': '2025',
                    'interview_round': '实习', 'interview_time': '2026-12-12 14:30',
                    'source_channel': '示例档案',
                }),
                'cand-demo-02': _normalize_profile({
                    'first_degree': '本科', 'first_school': '暨南大学',
                    'highest_degree': '本科', 'school_tier': '211',
                    'major': '软件工程', 'grad_year': '2026',
                    'interview_round': '一面', 'interview_time': '2026-12-14 10:00',
                    'source_channel': '示例档案',
                }),
            }
            for cid, prof in demo_profiles.items():
                conn.execute(
                    "UPDATE candidates SET profile_json = ? WHERE id = ? AND (profile_json IS NULL OR TRIM(profile_json) = '')",
                    (json.dumps(prof, ensure_ascii=False), cid),
                )


SKILL_SYNONYM_GROUPS: tuple[tuple[str, ...], ...] = (
    ('Kubernetes', 'K8s'),
    ('JavaScript', 'JS'),
    ('TypeScript', 'TS'),
    ('PostgreSQL', 'Postgres', 'PG'),
    ('MongoDB', 'Mongo'),
    ('Go', 'Golang'),
    ('Node.js', 'NodeJS'),
    ('React', 'React.js', 'ReactJS'),
    ('Vue', 'Vue.js', 'Vue3'),
    ('Docker', '容器化', 'Docker Compose'),
    ('CI/CD', 'CICD', '持续集成', 'GitHub Actions', 'GitLab CI'),
    ('FastAPI', 'Fast API'),
    ('PyTorch', 'Torch'),
    ('单元测试', 'Unit Test', 'pytest'),
    ('压测', '压力测试', '性能测试'),
    ('大模型', 'LLM', '大语言模型'),
    ('检索增强生成', 'RAG'),
    ('MCP', 'Model Context Protocol'),
)

_SKILL_SYNONYM_MAP: dict[str, tuple[str, ...]] = {
    alias.lower(): group
    for group in SKILL_SYNONYM_GROUPS
    for alias in group
}


def _skill_variants(skill: str) -> tuple[str, ...]:
    clean = skill.strip()
    if not clean:
        return ()
    group = _SKILL_SYNONYM_MAP.get(clean.lower(), ())
    seen: dict[str, None] = {clean: None}
    for alias in group:
        if alias.lower() != clean.lower():
            seen.setdefault(alias, None)
    return tuple(seen.keys())


def _single_skill_pattern_src(term: str) -> str:
    escaped = re.escape(term)
    # Use word boundaries for ASCII-only skills (e.g. "Go", "Java", "Git") so "Go" never matches "Google" or "MongoDB",
    # and "Java" never matches "JavaScript".
    if re.fullmatch(r'[A-Za-z0-9_+#.\-]+', term):
        return rf'(?<![A-Za-z0-9_]){escaped}(?![A-Za-z0-9_])'
    return escaped


def _skill_pattern(skill: str) -> re.Pattern[str]:
    variants = _skill_variants(skill)
    if not variants:
        return re.compile(r'(?!x)x')
    return re.compile('|'.join(_single_skill_pattern_src(v) for v in variants), re.IGNORECASE)


def skill_matches_text(text: str, skill: str) -> bool:
    if not text or not skill:
        return False
    return bool(_skill_pattern(skill).search(text))


def _first_quote_ci(text: str, skill: str) -> str | None:
    if not text or not skill:
        return None
    pattern = _skill_pattern(skill)
    for part in re.findall(r'[^。！？；\n\r]+[。！？；]?', text):
        if pattern.search(part):
            return part.strip()
    return None


BONUS_SKILLS = (
    'Python', 'SQL', 'FastAPI', 'Docker', 'Kubernetes', 'Redis', 'PostgreSQL', 'Go', 'Java',
    'TypeScript', 'React', 'Linux', 'Git', 'CI/CD', '单元测试', '压测', 'MCP', 'Prompt 设计',
    'PyTorch', '指标口径', '实验设计',
)
BONUS_NOTE = '岗位清单外的额外事实，供人工按需勾选纳入档案（不计分不排序）'
OUTPUT_PATTERN = re.compile(
    r'\d\s*(?:[%％倍万千]|ms(?![a-z]))|(?<![a-z0-9])P9[59](?![a-z0-9])|降低|提升|架构重构|开源|带教', re.I
)


class BonusStrengthItem(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: str = Field(default_factory=lambda: f'bonus-{uuid.uuid4().hex[:8]}', min_length=1, max_length=100)
    label: str = Field(min_length=1, max_length=100)
    source: Literal['evidence', 'claim', 'manual']
    quote: str = Field(min_length=1, max_length=20_000)
    selected: StrictBool = False
    note: str = Field(default=BONUS_NOTE, max_length=2000)


class BonusStrengthsPayload(BaseModel):
    model_config = ConfigDict(extra='forbid')
    strengths: list[BonusStrengthItem]


def _check_strength(item: dict) -> None:
    assert_no_automation_signals(item)
    if any('排名' in value for value in item.values() if isinstance(value, str)):
        raise ValueError('额外优势不得包含排名')


def _unique_strengths(items: list[dict]) -> list[dict]:
    unique = {}
    for item in items:
        unique.setdefault((item['label'].lower(), item['quote']), item)
    return list(unique.values())


def extract_bonus_strengths(*, required_skills: list[str], claim_text: str, evidence_text: str) -> list[dict]:
    patterns = {skill: _skill_pattern(skill) for skill in BONUS_SKILLS}
    remaining = {skill: pattern for skill, pattern in patterns.items()
                 if not any(pattern.search(required) for required in required_skills)}
    results = []
    for source, text in [('evidence', evidence_text), ('claim', claim_text)]:
        for sentence in re.findall(r'[^。！？；\n\r]+[。！？；]?', text):
            quote = sentence.strip()
            labels = [skill for skill, pattern in remaining.items() if pattern.search(quote)]
            if source == 'evidence' and OUTPUT_PATTERN.search(quote):
                labels.append('量化/工程产出')
            for label in labels:
                item = BonusStrengthItem(label=label, source=source, quote=quote).model_dump()
                _check_strength(item)
                remaining.pop(label, None)
                results = _unique_strengths([*results, item])
                if len(results) == 8:
                    return results
    return results


def _detect_low_info_hints(claim_text: str) -> list[str]:
    hints: list[str] = []
    for part in re.findall(r'[^。！？；\n\r]+[。！？；]?', claim_text or ''):
        clean = part.strip()
        if not clean:
            continue
        if any(re.search(pat, clean) for pat in LOW_INFO_PATTERNS) and not re.search(r'\d', clean):
            hints.append(f'原句「{clean[:60]}」偏概括，建议面试时追问具体场景、负责范围与可验证产出。')
    return hints[:3]


def run_fact_review(
    *,
    required_skills: list[str],
    claim_text: str,
    evidence_text: str,
    simulate_forged: bool = False,
) -> dict:
    """Deterministic, evidence-grounded skill review with zero scoring or ranking."""
    assert_no_automation_signals({'claim_text': claim_text, 'evidence_text': evidence_text})
    skills = [s.strip() for s in required_skills if isinstance(s, str) and s.strip()]
    items = []
    follow_ups = []
    counts = {'evidenced': 0, 'claim_only': 0, 'missing': 0}

    for idx, skill in enumerate(skills, start=1):
        rule_id = f'TECH-SKILL-{idx:02d}'
        ev_quote = _first_quote_ci(evidence_text, skill)
        cl_quote = _first_quote_ci(claim_text, skill)

        if ev_quote:
            counts['evidenced'] += 1
            items.append({
                'rule_id': rule_id,
                'skill': skill,
                'status': '有证据',
                'status_code': 'evidenced',
                'source': 'evidence',
                'quote': ev_quote,
                'note': '项目/产出材料中已命中原句，面试时可抽查实现细节与个人贡献边界。',
                'follow_up': f'在这个项目中，你具体用 {skill} 解决了什么问题？',
            })
        elif cl_quote:
            counts['claim_only'] += 1
            question = f'能举一个你亲自使用 {skill} 的例子，说说遇到的难点吗？'
            items.append({
                'rule_id': rule_id,
                'skill': skill,
                'status': '只是自称',
                'status_code': 'claim_only',
                'source': 'claim',
                'quote': cl_quote,
                'note': '仅在自述中出现，尚未在项目/产出材料中找到对应证据（待核实，不代表不具备）。',
                'follow_up': question,
            })
            follow_ups.append({'rule_id': rule_id, 'skill': skill, 'priority': '重点核实', 'question': question})
        else:
            counts['missing'] += 1
            question = f'当前材料未提及岗位关注的 {skill}，请问过往项目或学习中是否有相关实践？（缺失不等于不具备）'
            items.append({
                'rule_id': rule_id,
                'skill': skill,
                'status': '材料未覆盖',
                'status_code': 'missing',
                'source': 'none',
                'quote': None,
                'note': '当前提交材料未提及该技能，建议在面试中按岗位必要性补充了解。',
                'follow_up': question,
            })
            follow_ups.append({'rule_id': rule_id, 'skill': skill, 'priority': '补充了解', 'question': question})

    forged_check = {
        'enabled': simulate_forged,
        'blocked': False,
        'message': '所有结论均通过原句逐字溯源校验，无未命中原句的编造内容。',
    }
    if simulate_forged:
        forged_quote = '伪造的项目证明：独立完成千万级并发架构重构。'
        if forged_quote not in evidence_text and forged_quote not in claim_text:
            forged_check = {
                'enabled': True,
                'blocked': True,
                'message': f'防伪盖章已拦截 1 条伪造主张：「{forged_quote}」未出现在原始材料中，已拒绝写入报告。',
            }

    result = {
        'reviewed_at': now_iso(),
        'boundary_notice': '本报告仅做原文事实整理与面试追问提示，所有人事判断由 HR 人工独立作出。',
        'counts': counts,
        'items': items,
        'follow_ups': follow_ups,
        'low_info_hints': _detect_low_info_hints(claim_text),
        'forged_check': forged_check,
    }
    assert_no_automation_signals(result)
    return result


def build_workspace_learning_plan(*, job: dict, review: dict, interview: dict | None, human_decision: str) -> dict:
    if human_decision != 'passed':
        raise ValueError('仅可在 HR 人工明确确认「通过面试」后生成学习计划草稿')

    items = []
    for row in review.get('items', []):
        code = row.get('status_code')
        skill = row['skill']
        if code == 'missing':
            items.append({
                'skill': skill,
                'action': '要补',
                'horizon': '入职前 30 天',
                'goal': f'结合岗位「{job["title"]}」日常任务，从零补齐 {skill} 的基础规范与可复现小案例。',
                'milestone': f'提交 1 份包含 {skill} 实操记录的内部文档或代码仓库，由导师复核。',
                'basis': '当前材料未覆盖该岗位必要技能。',
            })
        elif code == 'claim_only':
            items.append({
                'skill': skill,
                'action': '先核实',
                'horizon': '入职前 14 天',
                'goal': f'通过真实业务小任务核实 {skill} 的熟练度，确认无需大面积重学或按需定向补强。',
                'milestone': f'在真实工作流中独立完成 1 次 {skill} 交付并留存可复查记录。',
                'basis': f'前期仅在自述中出现（{row.get("quote") or "待核实"}）。',
            })
        else:
            items.append({
                'skill': skill,
                'action': '先不补',
                'horizon': '保持观察',
                'goal': f'{skill} 已有可核查项目证据，入职后直接对齐团队规范即可，无需安排额外基础补课。',
                'milestone': '按正常入职引导完成团队流程对齐。',
                'basis': f'已有项目原句佐证（{row.get("quote") or "已核实"}）。',
            })

    interview_focus = (interview or {}).get('risk_or_gap_notes', '').strip()
    plan = {
        'generated_at': now_iso(),
        'status': 'draft',
        'approved_by': '',
        'approved_at': None,
        'employee_feedback': '',
        'kpi_warning': '本学习计划为人工审核草稿，严禁未经企业与员工双方确认直接绑定为自动考核 KPI。',
        'interview_focus': interview_focus,
        'items': items,
    }
    assert_no_automation_signals(plan)
    return plan


def render_candidate_markdown(job: dict, candidate: dict) -> str:
    review = candidate.get('review') or {}
    interview = candidate.get('interview') or {}
    plan = candidate.get('learning_plan') or {}
    profile = candidate.get('profile') or {}
    decision_map = {'pending': '待人工判断', 'passed': '已确认通过面试', 'not_proceeding': '暂不推进'}
    lines = [
        f'# 候选人评估与交接档案 · {candidate["name"]}',
        '',
        f'- 应聘岗位：{job["title"]}（{job.get("department") or "未填写部门"}）',
        f'- 当前阶段：{candidate["stage"]}',
    ]
    if profile.get('first_degree') or profile.get('first_school'):
        first_parts = ' · '.join(p for p in (profile.get('first_degree'), profile.get('first_school')) if p)
        lines.append(f'- 第一学历：{first_parts}')
    if profile.get('second_degree') or profile.get('second_school'):
        second_parts = ' · '.join(p for p in (profile.get('second_degree'), profile.get('second_school')) if p)
        lines.append(f'- 第二学历：{second_parts}')
    if profile.get('school_tier'):
        lines.append(f'- 院校标签：{profile["school_tier"]}')
    if profile.get('interview_round'):
        lines.append(f'- 当前面试阶段：{profile["interview_round"]}')
    if profile.get('interview_time'):
        lines.append(f'- 面试时间：{profile["interview_time"]}')
    lines.extend([
        f'- 人工决定：{decision_map.get(candidate["human_decision"], candidate["human_decision"])}',
        f'- 决定人 / 时间：{candidate.get("decision_by") or "未记录"} / {candidate.get("decision_at") or "—"}',
        f'- 人工决定理由：{candidate.get("decision_reason") or "（尚未填写）"}',
        '',
        '> 合规声明：AI 仅做原文事实整理、追问提示与学习计划草稿；不包含综合评分、排名或自动录用/淘汰结论。',
        '',
        '## 一、简历与项目事实核查',
    ])
    for item in review.get('items', []):
        quote = f'原句：「{item["quote"]}」' if item.get('quote') else '原句：当前材料未提及'
        lines.append(f'- **{item["skill"]}**（{item["status"]} · `{item["rule_id"]}`）：{quote}')
        lines.append(f'  - 建议追问：{item["follow_up"]}')
    if not review.get('items'):
        lines.append('- 尚未运行事实核查。')

    lines.extend(['', '## 二、HR 结构化面试报告（T2）'])
    if interview:
        lines.extend([
            f'- 面试官：{interview.get("interviewer") or "未填写"}',
            f'- 表达逻辑：{interview.get("expression_logic") or "未填写"}',
            f'- 项目思路：{interview.get("project_thinking") or "未填写"}',
            f'- 框架与应用：{interview.get("framework_usage") or "未填写"}',
            f'- 基础功底：{interview.get("fundamentals") or "未填写"}',
            f'- 追问核实与待关注点：{interview.get("risk_or_gap_notes") or "无"}',
        ])
    else:
        lines.append('- 尚未填写结构化面试报告。')

    lines.extend(['', '## 三、入职学习计划草稿'])
    if plan and plan.get('items'):
        lines.append(f'- 状态：{"已人工审核生效" if plan.get("status") == "approved" else "草稿（待人工审核）"}')
        if plan.get('employee_feedback'):
            lines.append(f'- 员工反馈：{plan["employee_feedback"]}')
        for item in plan['items']:
            lines.append(f'- **{item["skill"]}**【{item["action"]} · {item["horizon"]}】：{item["goal"]}（验收：{item["milestone"]}）')
    else:
        lines.append('- 尚未生成学习计划（仅在 HR 明确确认通过面试后生成）。')

    lines.extend(['', '## 四、岗位外额外优势记录（HR 已勾选纳入档案）'])
    selected = [item for item in candidate.get('bonus_strengths', []) if item['selected']]
    sources = {'evidence': '项目证据', 'claim': '个人自述', 'manual': 'HR 手动补记'}
    for item in selected:
        lines.append(f'- **{item["label"]}**【{sources[item["source"]]}】：{item["quote"]}')
    if not selected:
        lines.append('- 暂未勾选额外优势')
    return '\n'.join(lines) + '\n'


def _seed_default_data(conn: sqlite3.Connection) -> None:
    ts = now_iso()
    jobs = [
        {
            'id': 'job-data-analyst',
            'title': '数据分析师（商业增长）',
            'department': '数据与增长部',
            'industry': 'tech-computer',
            'required_skills': ['SQL', 'Python', '指标口径', '实验设计'],
            'jd_text': '岗位职责：独立完成 SQL 复杂取数、核心指标口径定义与对齐、A/B 实验设计与归因分析，并使用 Python 完成自动化报表与数据校验。',
        },
        {
            'id': 'job-backend-python',
            'title': 'Python 后端研发工程师',
            'department': '平台研发部',
            'industry': 'tech-computer',
            'required_skills': ['Python', 'FastAPI', 'SQL', 'Docker', '单元测试'],
            'jd_text': '岗位职责：负责基于 Python / FastAPI 的业务接口设计与开发，维护 SQL 数据库表结构，具备 Docker 部署与完整单元测试编写习惯。',
        },
        {
            'id': 'job-ai-engineer',
            'title': 'AI 应用与工作流工程师',
            'department': 'AI 创新实验室',
            'industry': 'tech-computer',
            'required_skills': ['Python', 'MCP', 'Prompt 设计', '评估测试', 'Git'],
            'jd_text': '岗位职责：负责企业级 AI Agent 工具链与 MCP 服务落地，编写可复现的评估测试集与 Prompt 规范，使用 Git 协同研发。',
        },
    ]
    for job in jobs:
        conn.execute(
            """
            INSERT INTO jobs (id, title, department, industry, required_skills_json, jd_text, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                job['id'], job['title'], job['department'], job['industry'],
                json.dumps(job['required_skills'], ensure_ascii=False), job['jd_text'], ts, ts,
            ),
        )

    c1_claim = '自评：熟悉 SQL 和 Python，参与过业务看板搭建，了解常用数据分析流程。'
    c1_evidence = '周报：本周用 SQL 完成核心留存表取数并核对历史数据。项目记录：使用 Python 编写自动化脚本校验每日报表字段。'
    c1_review = run_fact_review(
        required_skills=jobs[0]['required_skills'],
        claim_text=c1_claim,
        evidence_text=c1_evidence,
    )
    c1_interview = {
        'interviewer': '王敏（业务主管）',
        'expression_logic': '表达条理清晰，能先给结论再展开排查过程。',
        'project_thinking': '对留存口径拆解有实操经验，但在多渠道归因实验设计上缺少独立主导经历。',
        'framework_usage': 'SQL 窗口函数与 Python 数据校验脚本掌握扎实。',
        'fundamentals': '数据基础扎实，面对缺失指标口径时能主动提出核对方案。',
        'risk_or_gap_notes': '入职后需要重点补齐 A/B 实验设计与指标口径文档规范。',
        'updated_at': ts,
    }
    c1_profile = _normalize_profile({
        'first_degree': '本科',
        'first_school': '华南理工大学',
        'second_degree': '硕士',
        'second_school': '中山大学',
        'highest_degree': '硕士',
        'school_tier': '985',
        'major': '数据科学与大数据技术',
        'grad_year': '2025',
        'interview_round': '实习',
        'interview_time': '2026-12-10 14:30',
        'source_channel': '示例档案',
    })
    c1_plan = build_workspace_learning_plan(
        job=jobs[0], review=c1_review, interview=c1_interview, human_decision='passed'
    )
    conn.execute(
        """
        INSERT INTO candidates (
            id, job_id, name, stage, claim_text, evidence_text, review_json, interview_json,
            human_decision, decision_reason, decision_by, decision_at, learning_plan_json, profile_json, audit_log_json, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            'cand-demo-01', 'job-data-analyst', '林致远（示例）', 'learning_plan',
            c1_claim, c1_evidence, json.dumps(c1_review, ensure_ascii=False),
            json.dumps(c1_interview, ensure_ascii=False),
            'passed', 'SQL 与 Python 已有可核查项目证据，面试沟通与排查思路清晰，缺口项可通过入职 30 天计划补齐。',
            '李婷（HRBP）', ts, json.dumps(c1_plan, ensure_ascii=False),
            json.dumps(c1_profile, ensure_ascii=False),
            json.dumps([
                {'ts': ts, 'actor': '系统', 'action': '完成简历与项目事实核查'},
                {'ts': ts, 'actor': '王敏（业务主管）', 'action': '提交结构化面试报告'},
                {'ts': ts, 'actor': '李婷（HRBP）', 'action': '人工确认通过面试并生成学习计划草稿'},
            ], ensure_ascii=False),
            ts, ts,
        ),
    )

    c2_claim = '自评：熟练掌握 Python、FastAPI 和 Docker，负责过核心接口模块开发。'
    c2_evidence = 'Git 提交摘要：使用 FastAPI 实现用户认证与订单查询接口，编写了基础 SQL 查询。'
    c2_review = run_fact_review(
        required_skills=jobs[1]['required_skills'],
        claim_text=c2_claim,
        evidence_text=c2_evidence,
    )
    c2_profile = _normalize_profile({
        'first_degree': '本科',
        'first_school': '暨南大学',
        'highest_degree': '本科',
        'school_tier': '211',
        'major': '软件工程',
        'grad_year': '2026',
        'interview_round': '一面',
        'interview_time': '2026-12-14 10:00',
        'source_channel': '示例档案',
    })
    conn.execute(
        """
        INSERT INTO candidates (
            id, job_id, name, stage, claim_text, evidence_text, review_json, interview_json,
            human_decision, decision_reason, decision_by, decision_at, learning_plan_json, profile_json, audit_log_json, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            'cand-demo-02', 'job-backend-python', '陈思源（示例）', 'interview',
            c2_claim, c2_evidence, json.dumps(c2_review, ensure_ascii=False),
            None, 'pending', '', '', None, None,
            json.dumps(c2_profile, ensure_ascii=False),
            json.dumps([
                {'ts': ts, 'actor': '系统', 'action': '完成简历与项目事实核查，生成待核实追问清单'},
            ], ensure_ascii=False),
            ts, ts,
        ),
    )


    for candidate_id, job, claim, evidence in (
        ('cand-demo-01', jobs[0], c1_claim, c1_evidence),
        ('cand-demo-02', jobs[1], c2_claim, c2_evidence),
    ):
        strengths = extract_bonus_strengths(required_skills=job['required_skills'], claim_text=claim, evidence_text=evidence)
        conn.execute('UPDATE candidates SET bonus_strengths_json = ? WHERE id = ?',
                     (json.dumps(strengths, ensure_ascii=False), candidate_id))


def _normalize_profile(raw: dict | None = None) -> dict[str, str]:
    profile = dict(DEFAULT_PROFILE)
    if isinstance(raw, dict):
        for key in DEFAULT_PROFILE:
            if key in raw and raw[key] is not None:
                profile[key] = str(raw[key]).strip()
    if not profile['highest_degree']:
        profile['highest_degree'] = derive_highest_degree(
            profile['first_degree'], profile['second_degree'], profile['highest_degree'],
        )
    if not profile['school_tier']:
        profile['school_tier'] = infer_school_tier(profile['first_school'], profile['second_school'])
    if not profile['interview_round']:
        profile['interview_round'] = '简历初筛'
    return profile


def _row_to_job(row: sqlite3.Row) -> dict:
    return {
        'id': row['id'],
        'title': row['title'],
        'department': row['department'],
        'industry': row['industry'],
        'required_skills': json.loads(row['required_skills_json']),
        'jd_text': row['jd_text'],
        'created_at': row['created_at'],
        'updated_at': row['updated_at'],
    }


def _row_to_candidate(row: sqlite3.Row) -> dict:
    raw_profile = None
    if 'profile_json' in row.keys() and row['profile_json']:
        raw_profile = json.loads(row['profile_json'])
    return {
        'id': row['id'],
        'job_id': row['job_id'],
        'name': row['name'],
        'stage': row['stage'],
        'claim_text': row['claim_text'],
        'evidence_text': row['evidence_text'],
        'bonus_strengths': json.loads(row['bonus_strengths_json']),
        'review': json.loads(row['review_json']) if row['review_json'] else None,
        'interview': json.loads(row['interview_json']) if row['interview_json'] else None,
        'human_decision': row['human_decision'],
        'decision_reason': row['decision_reason'],
        'decision_by': row['decision_by'],
        'decision_at': row['decision_at'],
        'learning_plan': json.loads(row['learning_plan_json']) if row['learning_plan_json'] else None,
        'profile': _normalize_profile(raw_profile),
        'audit_log': json.loads(row['audit_log_json']) if row['audit_log_json'] else [],
        'created_at': row['created_at'],
        'updated_at': row['updated_at'],
    }


def list_jobs() -> list[dict]:
    init_db()
    with connect() as conn:
        rows = conn.execute('SELECT * FROM jobs ORDER BY created_at DESC').fetchall()
        return [_row_to_job(r) for r in rows]


def get_job(job_id: str) -> dict | None:
    init_db()
    with connect() as conn:
        row = conn.execute('SELECT * FROM jobs WHERE id = ?', (job_id,)).fetchone()
        return _row_to_job(row) if row else None


def create_job(*, title: str, department: str, industry: str, required_skills: list[str], jd_text: str) -> dict:
    init_db()
    skills = [s.strip() for s in required_skills if isinstance(s, str) and s.strip()]
    if not title.strip() or not skills:
        raise ValueError('岗位名称和至少 1 项必要技能不能为空')
    assert_no_automation_signals({'title': title, 'jd_text': jd_text, 'skills': skills})
    job_id = f'job-{uuid.uuid4().hex[:8]}'
    ts = now_iso()
    with connect() as conn:
        conn.execute(
            """
            INSERT INTO jobs (id, title, department, industry, required_skills_json, jd_text, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (job_id, title.strip(), department.strip(), industry.strip() or 'tech-computer',
             json.dumps(skills, ensure_ascii=False), jd_text.strip(), ts, ts),
        )
    return get_job(job_id)


def update_job(job_id: str, *, title: str, department: str, industry: str, required_skills: list[str], jd_text: str) -> dict | None:
    init_db()
    skills = [s.strip() for s in required_skills if isinstance(s, str) and s.strip()]
    if not title.strip() or not skills:
        raise ValueError('岗位名称和至少 1 项必要技能不能为空')
    assert_no_automation_signals({'title': title, 'jd_text': jd_text, 'skills': skills})
    ts = now_iso()
    with connect() as conn:
        cur = conn.execute(
            """
            UPDATE jobs SET title = ?, department = ?, industry = ?, required_skills_json = ?, jd_text = ?, updated_at = ?
            WHERE id = ?
            """,
            (title.strip(), department.strip(), industry.strip() or 'tech-computer',
             json.dumps(skills, ensure_ascii=False), jd_text.strip(), ts, job_id),
        )
        if cur.rowcount == 0:
            return None
    return get_job(job_id)


def delete_job(job_id: str) -> bool:
    init_db()
    with connect() as conn:
        cur = conn.execute('DELETE FROM jobs WHERE id = ?', (job_id,))
        return cur.rowcount > 0


def list_candidates(*, job_id: str | None = None, stage: str | None = None, q: str | None = None) -> list[dict]:
    init_db()
    clauses = []
    params: list[str] = []
    if job_id:
        clauses.append('job_id = ?')
        params.append(job_id)
    if stage:
        clauses.append('stage = ?')
        params.append(stage)
    if q and q.strip():
        clauses.append('(name LIKE ? OR claim_text LIKE ? OR evidence_text LIKE ?)')
        like = f'%{q.strip()}%'
        params.extend([like, like, like])
    where = f'WHERE {" AND ".join(clauses)}' if clauses else ''
    with connect() as conn:
        rows = conn.execute(f'SELECT * FROM candidates {where} ORDER BY updated_at DESC', params).fetchall()
        return [_row_to_candidate(r) for r in rows]


def get_candidate(candidate_id: str) -> dict | None:
    init_db()
    with connect() as conn:
        row = conn.execute('SELECT * FROM candidates WHERE id = ?', (candidate_id,)).fetchone()
        return _row_to_candidate(row) if row else None


def create_candidate(
    *,
    job_id: str,
    name: str,
    claim_text: str,
    evidence_text: str,
    profile: dict | None = None,
) -> dict:
    init_db()
    job = get_job(job_id)
    if not job:
        raise KeyError('找不到对应岗位')
    if not name.strip():
        raise ValueError('候选人姓名或代号不能为空')
    if profile is not None:
        assert_no_automation_signals(profile)
    normalized_profile = _normalize_profile(profile)
    assert_no_automation_signals(normalized_profile)
    review = run_fact_review(
        required_skills=job['required_skills'],
        claim_text=claim_text,
        evidence_text=evidence_text,
    )
    strengths = extract_bonus_strengths(
        required_skills=job['required_skills'], claim_text=claim_text, evidence_text=evidence_text,
    )
    cand_id = f'cand-{uuid.uuid4().hex[:8]}'
    ts = now_iso()
    audit = [{'ts': ts, 'actor': 'HR', 'action': f'创建候选人档案并完成首轮事实核查（岗位：{job["title"]}）'}]
    with connect() as conn:
        conn.execute(
            """
            INSERT INTO candidates (
                id, job_id, name, stage, claim_text, evidence_text, bonus_strengths_json, review_json, profile_json, audit_log_json, created_at, updated_at
            ) VALUES (?, ?, ?, 'resume_review', ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                cand_id, job_id, name.strip(), claim_text, evidence_text,
                json.dumps(strengths, ensure_ascii=False),
                json.dumps(review, ensure_ascii=False),
                json.dumps(normalized_profile, ensure_ascii=False),
                json.dumps(audit, ensure_ascii=False), ts, ts,
            ),
        )
    return get_candidate(cand_id)


def update_candidate_profile(candidate_id: str, updates: dict) -> dict | None:
    cand = get_candidate(candidate_id)
    if not cand:
        return None
    if not isinstance(updates, dict):
        raise ValueError('档案更新内容必须为字典对象')
    unknown_keys = set(updates.keys()) - set(DEFAULT_PROFILE.keys())
    if unknown_keys:
        raise ValueError(f'包含不支持的档案字段：{", ".join(sorted(unknown_keys))}')
    assert_no_automation_signals(updates)
    if any(isinstance(v, str) and re.search('排名|评分', v) for v in updates.values()):
        raise ValueError('档案内容含有禁用表述')

    merged = dict(cand['profile'])
    for key, val in updates.items():
        if val is not None:
            merged[key] = str(val).strip()

    explicit_highest = str(updates.get('highest_degree') or '').strip() if 'highest_degree' in updates else ''
    if not explicit_highest:
        seed_highest = '' if ('first_degree' in updates or 'second_degree' in updates) else merged['highest_degree']
        derived_deg = derive_highest_degree(merged['first_degree'], merged['second_degree'], seed_highest)
        if derived_deg:
            merged['highest_degree'] = derived_deg

    explicit_tier = str(updates.get('school_tier') or '').strip() if 'school_tier' in updates else ''
    if not explicit_tier:
        inferred_tier = infer_school_tier(merged['first_school'], merged['second_school'])
        if inferred_tier and (not merged['school_tier'] or 'first_school' in updates or 'second_school' in updates):
            merged['school_tier'] = inferred_tier

    if not merged['interview_round']:
        merged['interview_round'] = '简历初筛'

    assert_no_automation_signals(merged)
    ts = now_iso()
    audit = list(cand['audit_log'])
    audit.append({'ts': ts, 'actor': 'HR', 'action': '更新候选人学历与面试进度档案'})
    with connect() as conn:
        conn.execute(
            'UPDATE candidates SET profile_json = ?, audit_log_json = ?, updated_at = ? WHERE id = ?',
            (json.dumps(merged, ensure_ascii=False), json.dumps(audit[-40:], ensure_ascii=False), ts, candidate_id),
        )
    return get_candidate(candidate_id)


def save_candidate_cloud_insight(
    candidate_id: str,
    *,
    summary: str = '',
    follow_ups: list[str] | None = None,
    latency_ms: int | None = None,
) -> dict | None:
    cand = get_candidate(candidate_id)
    if not cand:
        return None
    insight = {
        'provider': 'huawei_agentarts',
        'summary': (summary or '').strip(),
        'follow_ups': [q.strip() for q in (follow_ups or []) if isinstance(q, str) and q.strip()][:6],
        'latency_ms': latency_ms,
        'updated_at': now_iso(),
    }
    assert_no_automation_signals(insight)
    review = dict(cand.get('review') or {})
    review['cloud_insight'] = insight
    ts = now_iso()
    audit = list(cand['audit_log'])
    audit.append({'ts': ts, 'actor': '华为云 AgentArts', 'action': '生成云端深度洞察与补充追问（已通过本地防伪合规校验）'})
    with connect() as conn:
        conn.execute(
            'UPDATE candidates SET review_json = ?, audit_log_json = ?, updated_at = ? WHERE id = ?',
            (json.dumps(review, ensure_ascii=False), json.dumps(audit[-40:], ensure_ascii=False), ts, candidate_id),
        )
    return get_candidate(candidate_id)


def update_candidate_materials(
    candidate_id: str,
    *,
    job_id: str | None = None,
    name: str | None = None,
    claim_text: str | None = None,
    evidence_text: str | None = None,
    simulate_forged: bool = False,
) -> dict | None:
    cand = get_candidate(candidate_id)
    if not cand:
        return None
    target_job_id = job_id.strip() if isinstance(job_id, str) and job_id.strip() else cand['job_id']
    job = get_job(target_job_id)
    if not job:
        raise KeyError('找不到对应岗位')
    next_name = name.strip() if isinstance(name, str) and name.strip() else cand['name']
    next_claim = claim_text if claim_text is not None else cand['claim_text']
    next_evidence = evidence_text if evidence_text is not None else cand['evidence_text']
    review = run_fact_review(
        required_skills=job['required_skills'],
        claim_text=next_claim,
        evidence_text=next_evidence,
        simulate_forged=simulate_forged,
    )
    retained = [item for item in cand['bonus_strengths'] if item['selected'] or item['source'] == 'manual']
    discovered = extract_bonus_strengths(
        required_skills=job['required_skills'], claim_text=next_claim, evidence_text=next_evidence,
    )
    strengths = _unique_strengths(retained + discovered)
    ts = now_iso()
    audit = list(cand['audit_log'])
    if target_job_id != cand['job_id']:
        action = f'切换应聘岗位为「{job["title"]}」并重跑事实核查'
    elif simulate_forged:
        action = '运行防伪盖章校验与事实核查'
    else:
        action = '更新材料并重跑事实核查'
    audit.append({'ts': ts, 'actor': 'HR', 'action': action})
    with connect() as conn:
        conn.execute(
            """
            UPDATE candidates
            SET job_id = ?, name = ?, claim_text = ?, evidence_text = ?, bonus_strengths_json = ?,
                review_json = ?, audit_log_json = ?, updated_at = ?
            WHERE id = ?
            """,
            (
                target_job_id, next_name, next_claim, next_evidence,
                json.dumps(strengths, ensure_ascii=False),
                json.dumps(review, ensure_ascii=False), json.dumps(audit[-40:], ensure_ascii=False), ts, candidate_id,
            ),
        )
    return get_candidate(candidate_id)


def save_bonus_strengths(candidate_id: str, strengths: list[dict]) -> dict | None:
    candidate = get_candidate(candidate_id)
    if not candidate:
        return None
    items = BonusStrengthsPayload(strengths=strengths).model_dump()['strengths']
    for item in items:
        _check_strength(item)
    items = _unique_strengths(items)
    count = sum(item['selected'] for item in items)
    ts = now_iso()
    audit = candidate['audit_log']
    audit.append({'ts': ts, 'actor': 'HR', 'action': f'更新额外优势记录：已纳入档案 {count} 项'})
    with connect() as conn:
        conn.execute(
            'UPDATE candidates SET bonus_strengths_json = ?, audit_log_json = ?, updated_at = ? WHERE id = ?',
            (json.dumps(items, ensure_ascii=False), json.dumps(audit[-40:], ensure_ascii=False), ts, candidate_id),
        )
    return get_candidate(candidate_id)


def save_interview_report(candidate_id: str, report: dict) -> dict | None:
    cand = get_candidate(candidate_id)
    if not cand:
        return None
    assert_no_automation_signals(report)
    ts = now_iso()
    payload = {
        'interviewer': str(report.get('interviewer', '')).strip(),
        'raw_notes': str(report.get('raw_notes', '')).strip(),
        'expression_logic': str(report.get('expression_logic', '')).strip(),
        'project_thinking': str(report.get('project_thinking', '')).strip(),
        'framework_usage': str(report.get('framework_usage', '')).strip(),
        'fundamentals': str(report.get('fundamentals', '')).strip(),
        'risk_or_gap_notes': str(report.get('risk_or_gap_notes', '')).strip(),
        'checked_skills': [s for s in report.get('checked_skills', []) if isinstance(s, str)],
        'updated_at': ts,
    }
    next_stage = cand['stage'] if cand['stage'] in ('decision', 'learning_plan', 'archived') else 'interview'
    audit = list(cand['audit_log'])
    audit.append({'ts': ts, 'actor': payload['interviewer'] or 'HR', 'action': '保存结构化面试报告（T2）'})
    with connect() as conn:
        conn.execute(
            """
            UPDATE candidates SET interview_json = ?, stage = ?, audit_log_json = ?, updated_at = ?
            WHERE id = ?
            """,
            (json.dumps(payload, ensure_ascii=False), next_stage, json.dumps(audit[-40:], ensure_ascii=False), ts, candidate_id),
        )
    return get_candidate(candidate_id)


def save_human_decision(candidate_id: str, *, decision: HumanDecision, reason: str, actor: str) -> dict | None:
    cand = get_candidate(candidate_id)
    if not cand:
        return None
    clean_reason = reason.strip()
    clean_actor = actor.strip() or 'HR 负责人'
    if decision != 'pending' and not clean_reason:
        raise ValueError('作出人工判断时必须填写具体理由以便留痕复查')
    ts = now_iso()
    next_stage = 'decision' if decision == 'pending' else ('learning_plan' if decision == 'passed' else 'archived')
    label = {'pending': '重置为待定', 'passed': '人工确认通过面试', 'not_proceeding': '人工决定暂不推进'}[decision]
    audit = list(cand['audit_log'])
    audit.append({'ts': ts, 'actor': clean_actor, 'action': f'{label}：{clean_reason or "无备注"}'})
    with connect() as conn:
        conn.execute(
            """
            UPDATE candidates
            SET human_decision = ?, decision_reason = ?, decision_by = ?, decision_at = ?, stage = ?, audit_log_json = ?, updated_at = ?
            WHERE id = ?
            """,
            (decision, clean_reason, clean_actor, ts, next_stage, json.dumps(audit[-40:], ensure_ascii=False), ts, candidate_id),
        )
    return get_candidate(candidate_id)


def generate_candidate_learning_plan(candidate_id: str) -> dict | None:
    cand = get_candidate(candidate_id)
    if not cand:
        return None
    job = get_job(cand['job_id'])
    if not job:
        return None
    review = cand['review'] or run_fact_review(
        required_skills=job['required_skills'],
        claim_text=cand['claim_text'],
        evidence_text=cand['evidence_text'],
    )
    plan = build_workspace_learning_plan(
        job=job,
        review=review,
        interview=cand['interview'],
        human_decision=cand['human_decision'],
    )
    ts = now_iso()
    audit = list(cand['audit_log'])
    audit.append({'ts': ts, 'actor': '系统', 'action': '基于人工确认通过面试生成学习计划草稿'})
    with connect() as conn:
        conn.execute(
            """
            UPDATE candidates SET learning_plan_json = ?, stage = 'learning_plan', audit_log_json = ?, updated_at = ?
            WHERE id = ?
            """,
            (json.dumps(plan, ensure_ascii=False), json.dumps(audit[-40:], ensure_ascii=False), ts, candidate_id),
        )
    return get_candidate(candidate_id)


def review_candidate_learning_plan(
    candidate_id: str,
    *,
    approved: bool,
    approved_by: str,
    employee_feedback: str,
) -> dict | None:
    cand = get_candidate(candidate_id)
    if not cand or not cand.get('learning_plan'):
        return None
    assert_no_automation_signals({'employee_feedback': employee_feedback, 'approved_by': approved_by})
    plan = dict(cand['learning_plan'])
    ts = now_iso()
    plan['status'] = 'approved' if approved else 'draft'
    plan['approved_by'] = approved_by.strip() if approved else ''
    plan['approved_at'] = ts if approved else None
    plan['employee_feedback'] = employee_feedback.strip()
    audit = list(cand['audit_log'])
    action = f'审核通过学习计划（审核人：{plan["approved_by"] or "HR"}）' if approved else '更新学习计划员工反馈（保持草稿）'
    audit.append({'ts': ts, 'actor': approved_by.strip() or 'HR', 'action': action})
    with connect() as conn:
        conn.execute(
            """
            UPDATE candidates SET learning_plan_json = ?, audit_log_json = ?, updated_at = ?
            WHERE id = ?
            """,
            (json.dumps(plan, ensure_ascii=False), json.dumps(audit[-40:], ensure_ascii=False), ts, candidate_id),
        )
    return get_candidate(candidate_id)


def delete_candidate(candidate_id: str) -> bool:
    init_db()
    with connect() as conn:
        cur = conn.execute('DELETE FROM candidates WHERE id = ?', (candidate_id,))
        return cur.rowcount > 0


class ExtensionCard(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: str = Field(min_length=1, max_length=120)
    name: str = Field(default='', max_length=80)
    text: str = Field(min_length=1, max_length=12_000)


class ExtensionScreenPayload(BaseModel):
    model_config = ConfigDict(extra='forbid')
    job_id: str = Field(min_length=1, max_length=80)
    cards: list[ExtensionCard] = Field(default_factory=list, max_length=50)
    min_matches: int = Field(default=1, ge=0, strict=True)
    must_have_skills: list[str] = Field(default_factory=list, max_length=20)


def screen_resume_cards(*, job: dict, cards: list[dict], min_matches: int = 1,
                        must_have_skills: list[str] | None = None) -> dict:
    required = job['required_skills']
    mandatory = {
        skill.strip().casefold()
        for skill in (must_have_skills or [])
        if isinstance(skill, str) and skill.strip()
    }
    inputs = {'cards': cards, 'required': required, 'mandatory': list(mandatory), 'job_id': job['id']}
    assert_no_automation_signals(inputs)
    if re.search('排名|评分', json.dumps(inputs, ensure_ascii=False)):
        raise ValueError('内容含有禁用表述')
    patterns = {skill: _skill_pattern(skill) for skill in required}
    effective_min = min(min_matches, len(patterns))
    results = []
    counts = {'recommended': 0, 'verify': 0, 'mismatch': 0}
    for card in cards:
        text = card['text']
        matched = [skill for skill, pattern in patterns.items() if pattern.search(text)]
        missing = [skill for skill in patterns if skill not in matched]
        evidence_quotes = [
            {'skill': skill, 'quote': quote}
            for skill in matched
            if (quote := _first_quote_ci(text, skill)) is not None
        ]
        strengths = extract_bonus_strengths(required_skills=required, claim_text='', evidence_text=text)
        meets_filter = len(matched) >= effective_min and mandatory.issubset(
            skill.casefold() for skill in matched
        )
        if not meets_filter or not matched:
            status = 'mismatch'
            status_label = '建议折叠'
            if not matched:
                reason = f'当前卡片文本未命中岗位所需技能（{"、".join(required)}），已建议视觉折叠（可随时展开，未提及不代表不具备）。'
            else:
                reason = f'仅命中 {"、".join(matched)}，未满足当前展示门槛（待核实：{"、".join(missing) or "无"}），已建议视觉折叠（可随时展开）。'
        elif not missing:
            status = 'recommended'
            status_label = '推荐重点看'
            reason = f'已命中全部 {len(matched)} 项岗位要求技能（{"、".join(matched)}），可优先人工核实项目细节。'
        else:
            status = 'verify'
            status_label = '建议核实'
            reason = f'已命中 {len(matched)}/{len(required)} 项（{"、".join(matched)}），待核实技能：{"、".join(missing)}（未提及不代表不具备）。'
        counts[status] += 1
        results.append({
            'id': card['id'],
            'name': card.get('name', ''),
            'status': status,
            'status_label': status_label,
            'matched_skills': matched,
            'missing_skills': missing,
            'bonus_labels': list(dict.fromkeys(item['label'] for item in strengths))[:3],
            'evidence_quotes': evidence_quotes,
            'meets_view_filter': meets_filter,
            'should_fold': not meets_filter,
            'reason': reason,
        })
    response = {
        'job_id': job['id'],
        'job_title': job['title'],
        'required_skills': required,
        'min_matches': effective_min,
        'counts': counts,
        'compliance_notice': '仅作本机页面视觉高亮与折叠辅助，不作自动化人事判断；未提及技能不代表不具备。',
        'results': results,
    }
    assert_no_automation_signals(response)
    return response


class JobPayload(BaseModel):
    model_config = ConfigDict(extra='forbid')
    title: str = Field(min_length=1, max_length=120)
    department: str = Field(default='', max_length=120)
    industry: str = Field(default='tech-computer', max_length=80)
    required_skills: list[str] = Field(min_length=1, max_length=20)
    jd_text: str = Field(default='', max_length=10_000)


class CandidateProfilePayload(BaseModel):
    model_config = ConfigDict(extra='forbid')
    first_degree: str | None = Field(default=None, max_length=40)
    first_school: str | None = Field(default=None, max_length=120)
    second_degree: str | None = Field(default=None, max_length=40)
    second_school: str | None = Field(default=None, max_length=120)
    highest_degree: str | None = Field(default=None, max_length=40)
    school_tier: str | None = Field(default=None, max_length=40)
    major: str | None = Field(default=None, max_length=120)
    grad_year: str | None = Field(default=None, max_length=20)
    interview_round: str | None = Field(default=None, max_length=40)
    interview_time: str | None = Field(default=None, max_length=60)
    source_channel: str | None = Field(default=None, max_length=60)
    doc_url: str | None = Field(default=None, max_length=500)


class CandidateCreatePayload(BaseModel):
    model_config = ConfigDict(extra='forbid')
    job_id: str = Field(min_length=1, max_length=80)
    name: str = Field(min_length=1, max_length=80)
    claim_text: str = Field(default='', max_length=20_000)
    evidence_text: str = Field(default='', max_length=20_000)
    profile: CandidateProfilePayload | None = None


class CandidateUpdatePayload(BaseModel):
    model_config = ConfigDict(extra='forbid')
    job_id: str | None = Field(default=None, max_length=80)
    name: str | None = Field(default=None, max_length=80)
    claim_text: str | None = Field(default=None, max_length=20_000)
    evidence_text: str | None = Field(default=None, max_length=20_000)
    simulate_forged: StrictBool = False


class InterviewPayload(BaseModel):
    model_config = ConfigDict(extra='forbid')
    interviewer: str = Field(default='', max_length=80)
    raw_notes: str = Field(default='', max_length=8000)
    expression_logic: str = Field(default='', max_length=4000)
    project_thinking: str = Field(default='', max_length=4000)
    framework_usage: str = Field(default='', max_length=4000)
    fundamentals: str = Field(default='', max_length=4000)
    risk_or_gap_notes: str = Field(default='', max_length=4000)
    checked_skills: list[str] = Field(default_factory=list, max_length=30)


class DecisionPayload(BaseModel):
    model_config = ConfigDict(extra='forbid')
    decision: HumanDecision
    reason: str = Field(default='', max_length=4000)
    actor: str = Field(default='', max_length=80)


class LearningPlanApprovalPayload(BaseModel):
    model_config = ConfigDict(extra='forbid')
    approved: StrictBool
    approved_by: str = Field(default='', max_length=80)
    employee_feedback: str = Field(default='', max_length=4000)
