const $ = id => document.getElementById(id);

function escapeHtml(value) {
  return String(value ?? '').replace(/[&<>"']/g, ch => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  }[ch]));
}

function bindScrollShowcase() {
  const navbar = $('navbar');
  if (navbar) {
    const syncNav = () => navbar.classList.toggle('scrolled', window.scrollY > 12);
    window.addEventListener('scroll', syncNav, { passive: true });
    syncNav();
  }

  // Zero-click scroll-driven 4-step system flow animation
  const chapters = [...document.querySelectorAll('.flow-chapter[data-flow-step]')];
  const scenes = [...document.querySelectorAll('.stage-scene[data-scene]')];
  const dots = [...document.querySelectorAll('.s-dot[data-dot]')];
  const fill = $('stage-progress-fill');
  const stage = $('sticky-stage');
  let activeStep = 0;

  function setFlowStep(step) {
    if (step === activeStep && stage?.dataset.activeStep === String(step)) return;
    activeStep = step;
    if (stage) stage.dataset.activeStep = String(step);
    if (fill) fill.style.width = `${((step + 1) / Math.max(1, chapters.length)) * 100}%`;
    chapters.forEach((el, idx) => el.classList.toggle('is-active', idx === step));
    scenes.forEach((el, idx) => el.classList.toggle('is-visible', idx === step));
    dots.forEach((el, idx) => el.classList.toggle('is-on', idx <= step));
  }

  if (chapters.length && 'IntersectionObserver' in window) {
    const observer = new IntersectionObserver(entries => {
      let best = null;
      for (const entry of entries) {
        if (entry.isIntersecting && (!best || entry.intersectionRatio > best.intersectionRatio)) {
          best = entry;
        }
      }
      if (best) setFlowStep(Number(best.target.dataset.flowStep) || 0);
    }, { rootMargin: '-28% 0px -38% 0px', threshold: [0.15, 0.4, 0.7] });
    chapters.forEach(ch => observer.observe(ch));
  }
  setFlowStep(0);

  // Fixwell Effect 1: 8-card picker -> highlight card, scroll to matching table row & flash pale blue
  const pickCards = [...document.querySelectorAll('.pick-card[data-pick]')];
  for (const card of pickCards) {
    card.addEventListener('click', () => {
      const key = card.dataset.pick;
      pickCards.forEach(c => c.classList.toggle('is-selected', c === card));
      const row = document.querySelector(`.matrix-table tr[data-row="${key}"]`);
      if (row) {
        row.scrollIntoView({ behavior: 'smooth', block: 'center' });
        row.classList.remove('flash-row');
        void row.offsetWidth;
        row.classList.add('flash-row');
        setTimeout(() => row.classList.remove('flash-row'), 1200);
      }
    });
  }
}

const STAGE_LABELS = {
  resume_review: '① 简历核查',
  interview: '② 面试报告',
  decision: '③ 待人工判断',
  learning_plan: '④ 学习计划',
  archived: '已归档',
};
const DECISION_LABELS = {
  pending: ['待人工判断', ''],
  passed: ['已确认通过面试', 'ok'],
  not_proceeding: ['暂不推进', 'danger'],
};

const state = {
  jobs: [],
  candidates: [],
  counts: {},
  filterJobId: '',
  filterStage: '',
  search: '',
  selectedId: null,
  selected: null,
  activeTab: 'review',
};

function fmtTime(iso) {
  if (!iso) return '—';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return new Intl.DateTimeFormat('zh-CN', {
    month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
  }).format(d);
}

function showToast(message, isError = false) {
  const bar = $('toast-bar');
  if (!bar) return;
  bar.textContent = message;
  bar.classList.toggle('error', isError);
  bar.hidden = false;
  clearTimeout(showToast._timer);
  showToast._timer = setTimeout(() => { bar.hidden = true; }, 4200);
}

async function withAiWorking({ title = '请稍候，AI 正在检测分析…', steps = ['正在逐句核对原始材料…'] }, taskFn) {
  const overlay = $('ai-working-overlay');
  const titleEl = $('ai-working-title');
  const subEl = $('ai-working-sub');
  if (!overlay) return taskFn();

  titleEl.textContent = title;
  subEl.textContent = steps[0] || '';
  overlay.hidden = false;
  const started = performance.now();
  let stepIdx = 0;
  const stepTimer = steps.length > 1
    ? setInterval(() => {
      stepIdx = (stepIdx + 1) % steps.length;
      subEl.textContent = steps[stepIdx];
    }, 360)
    : null;
  try {
    const result = await taskFn();
    const minMs = matchMedia('(prefers-reduced-motion: reduce)').matches ? 0 : 520;
    const remain = minMs - (performance.now() - started);
    if (remain > 0) await new Promise(r => setTimeout(r, remain));
    return result;
  } finally {
    if (stepTimer) clearInterval(stepTimer);
    overlay.hidden = true;
  }
}

async function api(path, options = {}) {
  const res = await fetch(path, {
    headers: { 'content-type': 'application/json', ...(options.headers || {}) },
    ...options,
  });
  const text = await res.text();
  let data = null;
  try { data = text ? JSON.parse(text) : null; } catch { data = text; }
  if (!res.ok) {
    const detail = (data && typeof data === 'object' && (data.detail || data.error)) || `HTTP ${res.status}`;
    throw new Error(detail);
  }
  return data;
}

function jobById(id) {
  return state.jobs.find(j => j.id === id) || null;
}

async function loadDashboard({ keepSelected = true } = {}) {
  const params = new URLSearchParams();
  if (state.filterJobId) params.set('job_id', state.filterJobId);
  if (state.filterStage) params.set('stage', state.filterStage);
  if (state.search.trim()) params.set('q', state.search.trim());
  const data = await api(`/api/v1/dashboard?${params}`);
  state.jobs = data.jobs || [];
  state.candidates = data.candidates || [];
  state.counts = data.counts || {};
  renderSidebar();
  renderCandidateList();

  if (keepSelected && state.selectedId && state.candidates.some(c => c.id === state.selectedId)) {
    await selectCandidate(state.selectedId, { keepTab: true });
  } else if (state.candidates.length) {
    await selectCandidate(state.candidates[0].id, { keepTab: false });
  } else {
    state.selectedId = null;
    state.selected = null;
    renderDetail();
  }
}

function renderSidebar() {
  $('total-count').textContent = state.counts.total || 0;
  for (const key of ['total', 'resume_review', 'interview', 'decision', 'learning_plan', 'archived']) {
    const el = $(`cnt-${key}`);
    if (el) el.textContent = state.counts[key] || 0;
  }
  for (const btn of $('stage-nav').querySelectorAll('.nav-item')) {
    btn.classList.toggle('active', btn.dataset.stage === state.filterStage && !state.filterJobId);
  }

  const jobList = $('job-list');
  jobList.replaceChildren();
  const allBtn = document.createElement('button');
  allBtn.type = 'button';
  allBtn.className = `nav-item ${!state.filterJobId ? 'active' : ''}`;
  allBtn.innerHTML = `<span>全部岗位</span><b>${state.counts.total || 0}</b>`;
  allBtn.addEventListener('click', () => { state.filterJobId = ''; loadDashboard(); });
  jobList.append(allBtn);

  for (const job of state.jobs) {
    const row = document.createElement('div');
    row.className = 'job-row';
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = `nav-item ${state.filterJobId === job.id ? 'active' : ''}`;
    const span = document.createElement('span');
    span.textContent = job.title;
    const count = document.createElement('b');
    count.textContent = job.candidate_count || 0;
    btn.append(span, count);
    btn.addEventListener('click', () => {
      state.filterJobId = job.id;
      state.filterStage = '';
      loadDashboard();
    });

    const edit = document.createElement('button');
    edit.type = 'button';
    edit.className = 'job-edit-btn';
    edit.title = '编辑岗位';
    edit.textContent = '✎';
    edit.addEventListener('click', () => openJobModal(job));

    row.append(btn, edit);
    jobList.append(row);
  }
}

function renderCandidateList() {
  const job = state.filterJobId ? jobById(state.filterJobId) : null;
  $('list-heading').textContent = job ? job.title : (STAGE_LABELS[state.filterStage] || '全部候选人');
  const container = $('candidate-list');
  container.replaceChildren();

  if (!state.candidates.length) {
    const empty = document.createElement('p');
    empty.className = 'subtitle';
    empty.style.padding = '16px 6px';
    empty.textContent = '当前筛选下暂无候选人，点击上方「+ 新增候选人」开始。';
    container.append(empty);
    return;
  }

  for (const c of state.candidates) {
    const card = document.createElement('button');
    card.type = 'button';
    card.className = `cand-card ${state.selectedId === c.id ? 'active' : ''}`;
    const counts = c.review?.counts || { evidenced: 0, claim_only: 0, missing: 0 };
    const jobName = jobById(c.job_id)?.title || '未关联岗位';

    const top = document.createElement('div');
    top.className = 'cand-card-top';
    const name = document.createElement('strong');
    name.textContent = c.name;
    const stage = document.createElement('span');
    stage.className = 'badge primary';
    stage.textContent = STAGE_LABELS[c.stage] || c.stage;
    top.append(name, stage);

    const sub = document.createElement('div');
    sub.className = 'cand-card-job';
    sub.textContent = jobName;

    const metrics = document.createElement('div');
    metrics.className = 'cand-metrics';
    metrics.innerHTML = `
      <span class="mini-tag ok">有证据 ${counts.evidenced}</span>
      <span class="mini-tag warn">待核实 ${counts.claim_only}</span>
      <span class="mini-tag miss">未覆盖 ${counts.missing}</span>
    `;

    card.append(top, sub, metrics);
    card.addEventListener('click', () => selectCandidate(c.id));
    container.append(card);
  }
}

async function selectCandidate(id, { keepTab = false } = {}) {
  state.selectedId = id;
  state.selected = await api(`/api/v1/candidates/${encodeURIComponent(id)}`);
  if (!keepTab) {
    const tabMap = { resume_review: 'review', interview: 'interview', decision: 'decision', learning_plan: 'plan', archived: 'decision' };
    state.activeTab = tabMap[state.selected.stage] || 'review';
  }
  renderCandidateList();
  renderDetail();
}

function setActiveTab(tab) {
  state.activeTab = tab;
  for (const btn of document.querySelectorAll('.step-tab')) {
    const on = btn.dataset.tab === tab;
    btn.classList.toggle('active', on);
    btn.setAttribute('aria-selected', String(on));
  }
  for (const panel of document.querySelectorAll('.tab-panel')) {
    panel.hidden = panel.dataset.panel !== tab;
  }
}

function renderDetail() {
  const c = state.selected;
  $('empty-detail').hidden = Boolean(c);
  $('detail-content').hidden = !c;
  if (!c) return;

  const job = jobById(c.job_id);
  $('cand-name').textContent = c.name;
  $('cand-stage-badge').textContent = STAGE_LABELS[c.stage] || c.stage;
  $('cand-stage-badge').className = 'badge primary';

  const [decText, decCls] = DECISION_LABELS[c.human_decision] || ['待定', ''];
  $('cand-decision-badge').textContent = decText;
  $('cand-decision-badge').className = `badge ${decCls}`;
  $('cand-subtitle').textContent = `${job ? job.title : '未知岗位'} · 必要技能：${(job?.required_skills || []).join(' / ')} · 更新于 ${fmtTime(c.updated_at)}`;

  const jobSelect = $('cand-job-select');
  if (jobSelect) {
    jobSelect.replaceChildren(...state.jobs.map(j => new Option(`岗位：${j.title}`, j.id)));
    jobSelect.value = c.job_id;
  }

  setActiveTab(state.activeTab);
  renderReviewTab(c);
  renderInterviewTab(c);
  renderDecisionTab(c, job);
  renderPlanTab(c);
}

function renderReviewTab(c) {
  const review = c.review || { counts: { evidenced: 0, claim_only: 0, missing: 0 }, items: [], low_info_hints: [] };
  const order = ['claim_only', 'missing', 'evidenced'];
  const items = [...(review.items || [])].sort((first, second) =>
    order.indexOf(first.status_code) - order.indexOf(second.status_code));
  const cardsEl = $('review-summary-cards');
  cardsEl.replaceChildren();

  const forged = review.forged_check;
  const forgedBox = $('forged-banner');
  if (forged?.blocked) {
    forgedBox.hidden = false;
    forgedBox.textContent = forged.message?.trim() || '防伪校验未通过。';
  } else {
    forgedBox.hidden = true;
  }

  const lowHints = (review.low_info_hints || []).filter(text => text?.trim());
  const lowBox = $('low-info-box');
  if (lowHints.length) {
    lowBox.hidden = false;
    lowBox.replaceChildren(...lowHints.map(text => {
      const p = document.createElement('p');
      p.textContent = text;
      return p;
    }));
  } else {
    lowBox.hidden = true;
  }

  const list = $('review-items');
  list.replaceChildren();
  const toggle = $('btn-toggle-reviews');
  let visible = [];
  function syncToggle() {
    toggle.disabled = !visible.length;
    toggle.textContent = visible.length && visible.every(card => card.open) ? '全部收起' : '全部展开';
  }
  toggle.onclick = () => {
    const expand = visible.some(card => !card.open);
    for (const card of visible) card.open = expand;
    syncToggle();
  };
  const cards = items.map(item => {
    const card = document.createElement('details');
    card.className = 'review-accordion';
    card.dataset.status = item.status_code;

    const head = document.createElement('summary');
    const skill = document.createElement('strong');
    skill.textContent = skill.title = item.skill;
    const badge = document.createElement('span');
    const cls = item.status_code === 'evidenced' ? 'ok' : item.status_code === 'claim_only' ? 'warn' : '';
    badge.className = `badge ${cls}`;
    badge.textContent = item.status_code === 'missing' ? '未覆盖' : item.status;
    const preview = document.createElement('span');
    preview.textContent = item.quote || item.note || '当前提交材料未提及该技能。';
    head.append(skill, badge, preview);
    const body = document.createElement('div');
    body.className = 'review-body';
    const note = document.createElement('p');
    note.textContent = [item.rule_id, item.note].filter(Boolean).join(' · ');

    const quote = document.createElement('div');
    quote.className = `quote-box ${item.quote ? '' : 'empty-quote'}`;
    quote.textContent = item.quote ? `原句：「${item.quote}」` : '当前提交材料未提及该技能。';

    const follow = document.createElement('div');
    follow.className = 'follow-up-row';
    const qSpan = document.createElement('span');
    qSpan.textContent = `建议追问：${item.follow_up}`;
    const copyBtn = document.createElement('button');
    copyBtn.type = 'button';
    copyBtn.className = 'btn btn-xs';
    copyBtn.textContent = '复制追问';
    copyBtn.addEventListener('click', async () => {
      try {
        await navigator.clipboard.writeText(item.follow_up);
        showToast(`已复制「${item.skill}」面试追问问题`);
      } catch {
        showToast('复制失败，请手动选中复制', true);
      }
    });
    follow.append(qSpan, copyBtn);

    body.append(quote, note, follow);
    card.append(head, body);
    list.append(card);
    return card;
  });
  for (const card of cards) card.ontoggle = () => {
    if (card.parentNode === list) syncToggle();
  };
  const filters = [
    ['all', '全部', ''], ['claim_only', '待核实', 'warn'],
    ['missing', '未覆盖', 'miss'], ['evidenced', '有证据', 'ok'],
  ];
  for (const [code, label, tone] of filters) {
    const matches = cards.filter(card => code === 'all' || card.dataset.status === code);
    const button = document.createElement('button');
    button.type = 'button';
    button.className = `metric-pill ${tone}`;
    button.textContent = `${label} (${matches.length})`;
    button.disabled = !matches.length && code !== 'all';
    button.setAttribute('aria-pressed', String(code === 'all'));
    button.onclick = () => {
      for (const pill of cardsEl.children) pill.setAttribute('aria-pressed', String(pill === button));
      visible = matches;
      for (const card of cards) {
        card.hidden = !matches.includes(card);
        card.open = card === matches[0] && card.dataset.status !== 'evidenced';
      }
      syncToggle();
    };
    cardsEl.append(button);
    if (code === 'all') button.onclick();
  }

  $('edit-claim').value = c.claim_text || '';
  $('edit-evidence').value = c.evidence_text || '';
}

function renderInterviewTab(c) {
  const iv = c.interview || {};
  if ($('iv-quick-notes')) $('iv-quick-notes').value = iv.raw_notes || '';
  $('iv-interviewer').value = iv.interviewer || '';
  $('iv-expression').value = iv.expression_logic || '';
  $('iv-project').value = iv.project_thinking || '';
  $('iv-framework').value = iv.framework_usage || '';
  $('iv-fundamentals').value = iv.fundamentals || '';
  $('iv-gaps').value = iv.risk_or_gap_notes || '';

  const checked = new Set(iv.checked_skills || []);
  const wrap = $('interview-checklist-wrap');
  wrap.replaceChildren();
  const toCheck = (c.review?.items || []).filter(i => i.status_code !== 'evidenced');
  if (toCheck.length) {
    for (const item of toCheck) {
      const label = document.createElement('label');
      label.className = 'check-pill';
      const input = document.createElement('input');
      input.type = 'checkbox';
      input.value = item.skill;
      input.checked = checked.has(item.skill);
      const span = document.createElement('span');
      span.textContent = `已当面核实：${item.skill}（${item.status}）`;
      label.append(input, span);
      wrap.append(label);
    }
  }
}

function renderDecisionTab(c, job) {
  const counts = c.review?.counts || { evidenced: 0, claim_only: 0, missing: 0 };
  const iv = c.interview;
  $('decision-fact-recap').innerHTML = `
    <div><strong>事实核查汇总（无评分）：</strong>${escapeHtml(job?.title || '')} 必要技能中，有证据 ${counts.evidenced} 项 · 待核实 ${counts.claim_only} 项 · 未覆盖 ${counts.missing} 项。</div>
    <div><strong>面试报告状态：</strong>${iv ? `已由 ${escapeHtml(iv.interviewer || '面试官')} 提交（${escapeHtml(fmtTime(iv.updated_at))}）` : '尚未填写结构化面试报告'}</div>
  `;
  for (const radio of document.querySelectorAll('input[name="human-decision"]')) {
    radio.checked = radio.value === (c.human_decision || 'pending');
  }
  $('dec-actor').value = c.decision_by || '';
  $('dec-reason').value = c.decision_reason || '';

  const log = $('audit-log');
  log.replaceChildren();
  for (const entry of [...(c.audit_log || [])].reverse()) {
    const li = document.createElement('li');
    const left = document.createElement('span');
    left.textContent = `${entry.actor || '系统'} · ${entry.action}`;
    const time = document.createElement('time');
    time.textContent = fmtTime(entry.ts);
    li.append(left, time);
    log.append(li);
  }
}

function renderPlanTab(c) {
  const unlocked = c.human_decision === 'passed';
  $('plan-locked').hidden = unlocked;
  $('plan-unlocked').hidden = !unlocked;
  if (!unlocked) return;

  const plan = c.learning_plan;
  const container = $('plan-items');
  container.replaceChildren();
  $('plan-approval-form').hidden = !plan;

  if (!plan || !plan.items?.length) {
    const p = document.createElement('p');
    p.className = 'subtitle';
    p.textContent = '点击右上角「生成 / 刷新学习计划草稿」，将基于已核实的技能缺口自动生成带期限的入职学习建议。';
    container.append(p);
    return;
  }

  for (const item of plan.items) {
    const card = document.createElement('div');
    card.className = 'plan-item';
    const cls = item.action === '先不补' ? 'ok' : item.action === '先核实' ? 'warn' : 'primary';
    card.innerHTML = `
      <div class="plan-item-head">
        <strong>${escapeHtml(item.skill)}</strong>
        <div><span class="badge ${cls}">${escapeHtml(item.action)}</span> <span class="badge">${escapeHtml(item.horizon)}</span></div>
      </div>
      <div>${escapeHtml(item.goal)}</div>
      <div class="subtitle">验收方式：${escapeHtml(item.milestone)} · 依据：${escapeHtml(item.basis)}</div>
    `;
    container.append(card);
  }

  $('plan-approver').value = plan.approved_by || '';
  $('plan-feedback').value = plan.employee_feedback || '';
  $('btn-approve-plan').textContent = plan.status === 'approved' ? '已审核生效（点击更新）' : '人工审核通过并生效';
}

function openJobModal(job = null) {
  $('job-modal-title').textContent = job ? '编辑招聘岗位' : '新建招聘岗位';
  $('job-id').value = job ? job.id : '';
  $('job-title').value = job ? job.title : '';
  $('job-dept').value = job ? job.department : '';
  $('job-skills').value = job ? (job.required_skills || []).join(', ') : '';
  $('job-jd').value = job ? job.jd_text : '';
  $('btn-delete-job').hidden = !job;
  $('job-modal').showModal();
}

function openCandModal() {
  const select = $('new-cand-job');
  select.replaceChildren(new Option('自动匹配最契合岗位', ''));
  for (const j of state.jobs) {
    select.append(new Option(j.title, j.id));
  }
  if (state.filterJobId) select.value = state.filterJobId;
  $('new-cand-name').value = '';
  $('modal-resume-file').value = '';
  $('modal-resume-text').value = '';
  $('cand-modal').showModal();
}

async function scanAndCreateCandidate({ file = null, rawText = '', jobId = '', name = '' }) {
  return withAiWorking({
    title: '请稍候，AI 正在扫描简历…',
    steps: ['正在提取简历原文与姓名…', '正在自动拆解自述与项目证据…', '正在逐句比对岗位技能并生成追问…'],
  }, async () => {
    const form = new FormData();
    if (file) form.append('file', file);
    if (rawText) form.append('raw_text', rawText);
    if (jobId) form.append('job_id', jobId);
    if (name) form.append('name', name);
    const res = await fetch('/api/v1/candidates/scan', { method: 'POST', body: form });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || data.error || `HTTP ${res.status}`);
    state.selectedId = data.candidate.id;
    await loadDashboard({ keepSelected: true });
    setActiveTab('review');
    const jobTitle = jobById(data.candidate.job_id)?.title || '岗位';
    showToast(`已自动扫描「${data.candidate.name}」并匹配「${jobTitle}」，事实核查已完成`);
    return data;
  });
}

function bindFileImport(inputId, targetTextareaId) {
  $(inputId).addEventListener('change', async e => {
    const file = e.target.files?.[0];
    if (!file) return;
    const text = await file.text();
    $(targetTextareaId).value = text;
    showToast(`已导入文件「${file.name}」，点击「保存材料并重新核查」生效`);
    e.target.value = '';
  });
}

function bindEvents() {
  for (const btn of $('stage-nav').querySelectorAll('.nav-item')) {
    btn.addEventListener('click', () => {
      state.filterStage = btn.dataset.stage;
      state.filterJobId = '';
      loadDashboard();
    });
  }
  for (const btn of document.querySelectorAll('.step-tab')) {
    btn.addEventListener('click', () => setActiveTab(btn.dataset.tab));
  }
  for (const btn of document.querySelectorAll('[data-close]')) {
    btn.addEventListener('click', () => $(btn.dataset.close).close());
  }

  let searchTimer;
  $('search-input').addEventListener('input', e => {
    state.search = e.target.value;
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => loadDashboard(), 200);
  });

  $('btn-new-job').addEventListener('click', () => openJobModal(null));
  $('btn-new-candidate').addEventListener('click', openCandModal);
  $('btn-top-new-cand')?.addEventListener('click', openCandModal);
  $('btn-empty-add').addEventListener('click', openCandModal);
  $('btn-open-paste')?.addEventListener('click', openCandModal);
  $('btn-goto-decision').addEventListener('click', () => setActiveTab('decision'));

  // Batch file upload & drag-and-drop resume scanning
  async function scanFilesBatch(fileList) {
    const files = [...(fileList || [])].filter(Boolean);
    if (!files.length) return;
    let okCount = 0;
    const errors = [];
    for (const file of files) {
      try {
        await scanAndCreateCandidate({ file, jobId: state.filterJobId });
        okCount++;
      } catch (err) {
        errors.push(`${file.name}：${err.message}`);
      }
    }
    if (files.length > 1) {
      showToast(
        errors.length ? `已扫描 ${okCount}/${files.length} 份简历；失败：${errors[0]}` : `已批量扫描完成 ${okCount} 份简历并生成核查清单`,
        errors.length > 0 && okCount === 0
      );
    } else if (errors.length) {
      showToast(errors[0], true);
    }
  }

  $('quick-resume-file')?.addEventListener('change', async e => {
    await scanFilesBatch(e.target.files);
    e.target.value = '';
  });

  // Global drag-and-drop anywhere on workspace window
  const globalOverlay = $('global-drop-overlay');
  let dragDepth = 0;
  if (globalOverlay) {
    window.addEventListener('dragenter', e => {
      if (!e.dataTransfer?.types?.includes('Files')) return;
      e.preventDefault();
      dragDepth++;
      globalOverlay.hidden = false;
    });
    window.addEventListener('dragover', e => {
      if (!e.dataTransfer?.types?.includes('Files')) return;
      e.preventDefault();
    });
    window.addEventListener('dragleave', e => {
      if (!e.dataTransfer?.types?.includes('Files')) return;
      dragDepth = Math.max(0, dragDepth - 1);
      if (dragDepth === 0) globalOverlay.hidden = true;
    });
    window.addEventListener('drop', async e => {
      if (!e.dataTransfer?.files?.length) return;
      e.preventDefault();
      dragDepth = 0;
      globalOverlay.hidden = true;
      await scanFilesBatch(e.dataTransfer.files);
    });
  }

  $('btn-open-materials')?.addEventListener('click', () => $('materials-modal')?.showModal());

  $('cand-job-select')?.addEventListener('change', async e => {
    if (!state.selected || !e.target.value || e.target.value === state.selected.job_id) return;
    try {
      await withAiWorking({
        title: '请稍候，AI 正在按新岗位重新核查…',
        steps: ['正在读取新岗位必要技能清单…', '正在逐句重新比对简历与项目证据…'],
      }, async () => {
        state.selected = await api(`/api/v1/candidates/${encodeURIComponent(state.selected.id)}`, {
          method: 'PUT',
          body: JSON.stringify({ job_id: e.target.value }),
        });
        await loadDashboard({ keepSelected: true });
      });
      showToast('已切换应聘岗位并按新技能清单重新完成核查');
    } catch (err) {
      showToast(err.message, true);
    }
  });

  $('btn-sample-scan')?.addEventListener('click', async () => {
    const sampleResume = [
      '姓名：周明',
      '自我评价',
      '熟悉 Python、FastAPI、SQL 与 Docker，具备良好的工程协作能力。',
      '项目经历',
      '1. 订单与权限后端服务：使用 Python 与 FastAPI 重构核心订单查询接口，编写 SQL 慢查询优化脚本，接口 P95 延迟降低 42%。',
      '2. 自动化测试建设：为关键接口补充 30+ 单元测试用例并接入 CI。',
    ].join('\n');
    try {
      await scanAndCreateCandidate({ rawText: sampleResume, jobId: state.filterJobId });
    } catch (err) {
      showToast(err.message, true);
    }
  });

  // One-click quick decision reasons
  for (const btn of document.querySelectorAll('[data-reason]')) {
    btn.addEventListener('click', () => {
      $('dec-reason').value = btn.dataset.reason;
      showToast('已填入快捷理由，可按需微调后保存');
    });
  }

  // One-click AI draft structured interview from short memo
  $('btn-draft-interview')?.addEventListener('click', async () => {
    if (!state.selected) return;
    const rawNotes = $('iv-quick-notes').value.trim();
    if (!rawNotes) { showToast('请先在上方写两句面试纪要', true); return; }
    try {
      const draft = await withAiWorking({
        title: '请稍候，AI 正在整理面试报告…',
        steps: ['正在拆解面试纪要…', '正在按 T2 模板填充 4 维结构化字段…'],
      }, () => api(`/api/v1/candidates/${encodeURIComponent(state.selected.id)}/interview/draft`, {
        method: 'POST',
        body: JSON.stringify({ raw_notes: rawNotes, interviewer: $('iv-interviewer').value.trim() }),
      }));
      $('iv-interviewer').value = draft.interviewer || '';
      $('iv-expression').value = draft.expression_logic || '';
      $('iv-project').value = draft.project_thinking || '';
      $('iv-framework').value = draft.framework_usage || '';
      $('iv-fundamentals').value = draft.fundamentals || '';
      $('iv-gaps').value = draft.risk_or_gap_notes || '';
      const details = $('iv-details');
      if (details) details.open = true;
      showToast('已自动整理为 4 维报告草稿，核对无误后点击「保存面试报告」');
    } catch (err) {
      showToast(err.message, true);
    }
  });

  bindFileImport('file-claim', 'edit-claim');
  bindFileImport('file-evidence', 'edit-evidence');

  $('job-form').addEventListener('submit', async e => {
    e.preventDefault();
    const id = $('job-id').value;
    const skills = $('job-skills').value.split(/[,，\n]/).map(s => s.trim()).filter(Boolean);
    const payload = {
      title: $('job-title').value.trim(),
      department: $('job-dept').value.trim(),
      industry: 'tech-computer',
      required_skills: skills,
      jd_text: $('job-jd').value.trim(),
    };
    try {
      if (id) await api(`/api/v1/jobs/${encodeURIComponent(id)}`, { method: 'PUT', body: JSON.stringify(payload) });
      else await api('/api/v1/jobs', { method: 'POST', body: JSON.stringify(payload) });
      $('job-modal').close();
      await loadDashboard();
      showToast(id ? '岗位配置已更新' : '新岗位已创建');
    } catch (err) {
      showToast(err.message, true);
    }
  });

  $('btn-delete-job').addEventListener('click', async () => {
    const id = $('job-id').value;
    if (!id || !confirm('确认删除该岗位及其关联候选人档案？')) return;
    try {
      await api(`/api/v1/jobs/${encodeURIComponent(id)}`, { method: 'DELETE' });
      if (state.filterJobId === id) state.filterJobId = '';
      $('job-modal').close();
      await loadDashboard({ keepSelected: false });
      showToast('岗位已删除');
    } catch (err) {
      showToast(err.message, true);
    }
  });

  $('cand-form').addEventListener('submit', async e => {
    e.preventDefault();
    const file = $('modal-resume-file').files?.[0] || null;
    const rawText = $('modal-resume-text').value.trim();
    if (!file && !rawText) {
      showToast('请上传简历文件或粘贴整段简历文本', true);
      return;
    }
    try {
      await scanAndCreateCandidate({
        file,
        rawText,
        jobId: $('new-cand-job').value,
        name: $('new-cand-name').value.trim(),
      });
      $('cand-modal').close();
    } catch (err) {
      showToast(err.message, true);
    }
  });

  $('btn-rerun-review').addEventListener('click', async () => {
    if (!state.selected) return;
    try {
      await withAiWorking({
        title: '请稍候，AI 正在重新核查材料…',
        steps: ['正在读取补充材料…', '正在逐句重算证据与追问清单…'],
      }, async () => {
        state.selected = await api(`/api/v1/candidates/${encodeURIComponent(state.selected.id)}`, {
          method: 'PUT',
          body: JSON.stringify({ claim_text: $('edit-claim').value, evidence_text: $('edit-evidence').value, simulate_forged: false }),
        });
        await loadDashboard({ keepSelected: true });
      });
      $('materials-modal')?.close();
      showToast('材料已保存并完成重新核查');
    } catch (err) {
      showToast(err.message, true);
    }
  });

  $('btn-test-forged').addEventListener('click', async () => {
    if (!state.selected) return;
    try {
      await withAiWorking({
        title: '请稍候，AI 正在执行防伪盖章校验…',
        steps: ['正在注入模拟伪造原句…', '正在逐字比对原始材料并拦截未命中主张…'],
      }, async () => {
        state.selected = await api(`/api/v1/candidates/${encodeURIComponent(state.selected.id)}`, {
          method: 'PUT',
          body: JSON.stringify({ claim_text: $('edit-claim').value, evidence_text: $('edit-evidence').value, simulate_forged: true }),
        });
        renderDetail();
      });
      showToast('防伪盖章已成功拦截模拟伪造原句');
    } catch (err) {
      showToast(err.message, true);
    }
  });

  $('btn-save-interview').addEventListener('click', async () => {
    if (!state.selected) return;
    const rawNotes = $('iv-quick-notes')?.value.trim() || '';
    const allEmpty = ![$('iv-expression').value, $('iv-project').value, $('iv-framework').value, $('iv-fundamentals').value, $('iv-gaps').value]
      .some(v => v.trim());
    try {
      if (allEmpty && rawNotes) {
        const draft = await api(`/api/v1/candidates/${encodeURIComponent(state.selected.id)}/interview/draft`, {
          method: 'POST',
          body: JSON.stringify({ raw_notes: rawNotes, interviewer: $('iv-interviewer').value.trim() }),
        });
        $('iv-interviewer').value = draft.interviewer || '';
        $('iv-expression').value = draft.expression_logic || '';
        $('iv-project').value = draft.project_thinking || '';
        $('iv-framework').value = draft.framework_usage || '';
        $('iv-fundamentals').value = draft.fundamentals || '';
        $('iv-gaps').value = draft.risk_or_gap_notes || '';
      }
      const checked_skills = [...$('interview-checklist-wrap').querySelectorAll('input:checked')].map(i => i.value);
      state.selected = await api(`/api/v1/candidates/${encodeURIComponent(state.selected.id)}/interview`, {
        method: 'POST',
        body: JSON.stringify({
          interviewer: $('iv-interviewer').value.trim(),
          raw_notes: rawNotes,
          expression_logic: $('iv-expression').value.trim(),
          project_thinking: $('iv-project').value.trim(),
          framework_usage: $('iv-framework').value.trim(),
          fundamentals: $('iv-fundamentals').value.trim(),
          risk_or_gap_notes: $('iv-gaps').value.trim(),
          checked_skills,
        }),
      });
      await loadDashboard({ keepSelected: true });
      showToast('结构化面试报告已保存');
    } catch (err) {
      showToast(err.message, true);
    }
  });

  $('btn-save-decision').addEventListener('click', async () => {
    if (!state.selected) return;
    const decision = document.querySelector('input[name="human-decision"]:checked')?.value || 'pending';
    try {
      state.selected = await api(`/api/v1/candidates/${encodeURIComponent(state.selected.id)}/decision`, {
        method: 'POST',
        body: JSON.stringify({
          decision,
          actor: $('dec-actor').value.trim(),
          reason: $('dec-reason').value.trim(),
        }),
      });
      await loadDashboard({ keepSelected: true });
      showToast('人工判断已保存并写入审计留痕');
    } catch (err) {
      showToast(err.message, true);
    }
  });

  $('btn-gen-plan').addEventListener('click', async () => {
    if (!state.selected) return;
    try {
      await withAiWorking({
        title: '请稍候，AI 正在编排学习计划草稿…',
        steps: ['正在结合核查缺口与面试观察…', '正在生成 14/30 天学习目标与验收里程碑…'],
      }, async () => {
        state.selected = await api(`/api/v1/candidates/${encodeURIComponent(state.selected.id)}/learning-plan`, { method: 'POST' });
        await loadDashboard({ keepSelected: true });
      });
      showToast('学习计划草稿已生成，请人工审核并与员工确认');
    } catch (err) {
      showToast(err.message, true);
    }
  });

  async function submitPlanApproval(approved) {
    if (!state.selected) return;
    try {
      state.selected = await api(`/api/v1/candidates/${encodeURIComponent(state.selected.id)}/learning-plan/approve`, {
        method: 'POST',
        body: JSON.stringify({
          approved,
          approved_by: $('plan-approver').value.trim(),
          employee_feedback: $('plan-feedback').value.trim(),
        }),
      });
      await loadDashboard({ keepSelected: true });
      showToast(approved ? '学习计划已人工审核生效' : '员工反馈已保存（保持草稿）');
    } catch (err) {
      showToast(err.message, true);
    }
  }
  $('btn-save-plan-draft').addEventListener('click', () => submitPlanApproval(false));
  $('btn-approve-plan').addEventListener('click', () => submitPlanApproval(true));

  $('btn-export-md').addEventListener('click', async () => {
    if (!state.selected) return;
    try {
      const res = await fetch(`/api/v1/candidates/${encodeURIComponent(state.selected.id)}/export`);
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const md = await res.text();
      const blob = new Blob([md], { type: 'text/markdown;charset=utf-8' });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `${state.selected.name}-评估档案.md`;
      a.click();
      URL.revokeObjectURL(url);
      showToast('已导出 Markdown 评估档案');
    } catch (err) {
      showToast(`导出失败：${err.message}`, true);
    }
  });

  $('btn-delete-cand').addEventListener('click', async () => {
    if (!state.selected || !confirm(`确认删除「${state.selected.name}」的评估档案？`)) return;
    try {
      await api(`/api/v1/candidates/${encodeURIComponent(state.selected.id)}`, { method: 'DELETE' });
      state.selectedId = null;
      await loadDashboard({ keepSelected: false });
      showToast('候选人档案已删除');
    } catch (err) {
      showToast(err.message, true);
    }
  });
}

bindScrollShowcase();
if ($('candidate-list')) {
  bindEvents();
  loadDashboard().catch(err => showToast(`加载失败：${err.message}`, true));
}
