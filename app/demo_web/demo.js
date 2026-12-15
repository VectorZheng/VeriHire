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

const TAB_ORDER = ['review', 'interview', 'decision', 'plan'];

function smoothTransition(updateFn, direction = 'fade') {
  const reduced = window.matchMedia?.('(prefers-reduced-motion: reduce)')?.matches;
  if (reduced || typeof document.startViewTransition !== 'function') {
    updateFn();
    return;
  }
  document.documentElement.dataset.vtDir = direction;
  try {
    const vt = document.startViewTransition(() => updateFn());
    vt.finished.finally(() => { delete document.documentElement.dataset.vtDir; });
  } catch {
    delete document.documentElement.dataset.vtDir;
    updateFn();
  }
}

function showToast(message, isError = false) {
  const bar = $('toast-bar');
  if (!bar) return;
  bar.textContent = message;
  bar.classList.toggle('error', isError);
  bar.hidden = false;
  requestAnimationFrame(() => bar.classList.add('is-visible'));
  bar.title = '点击关闭提示';
  const hide = () => {
    bar.classList.remove('is-visible');
    clearTimeout(showToast._hideTimer);
    showToast._hideTimer = setTimeout(() => { bar.hidden = true; }, 280);
  };
  bar.onclick = hide;
  clearTimeout(showToast._timer);
  clearTimeout(showToast._hideTimer);
  showToast._timer = setTimeout(hide, isError ? 6800 : 4200);
}

async function withAiWorking({ title = '请稍候，AI 正在检测分析…', steps = ['正在逐句核对原始材料…'] }, taskFn) {
  const overlay = $('ai-working-overlay');
  const titleEl = $('ai-working-title');
  const subEl = $('ai-working-sub');
  if (!overlay) return taskFn();

  titleEl.textContent = title;
  subEl.textContent = steps[0] || '';
  overlay.hidden = false;
  requestAnimationFrame(() => overlay.classList.add('is-visible'));
  let stepIdx = 0;
  const stepTimer = steps.length > 1
    ? setInterval(() => {
      stepIdx = (stepIdx + 1) % steps.length;
      subEl.textContent = steps[stepIdx];
    }, 360)
    : null;
  try {
    return await taskFn();
  } finally {
    if (stepTimer) clearInterval(stepTimer);
    overlay.classList.remove('is-visible');
    setTimeout(() => {
      if (!overlay.classList.contains('is-visible')) overlay.hidden = true;
    }, 240);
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

const cloudNotice = '由华为云 AgentArts 推理并通过本地防伪校验';

function engineNotice(response) {
  return response?.engine_meta?.cloud_used === true ? `；${cloudNotice}` : '';
}

function bindAgentArts() {
  const trigger = $('btn-agentarts-config');
  const modal = $('agentarts-modal');
  const settings = $('aa-settings');
  const key = $('aa-key');
  const clear = $('aa-clear');
  const result = $('aa-result');
  const test = $('aa-test');
  let busy = false;
  let summary = '';

  function report(message, error = false) {
    result.textContent = message;
    result.classList.toggle('error', error);
  }

  function render(status) {
    if (typeof status?.configured !== 'boolean' || !Array.isArray(status.mcp_tools)) throw new Error();
    trigger.classList.toggle('cloud', status.configured);
    trigger.textContent = status.configured ? '云端 AI · 已连接' : '云端 AI · 本地运行';
    $('aa-endpoint').value = status.endpoint || '';
    $('aa-app').value = status.app_id || '';
    $('aa-mask').textContent = `当前 Key：${status.api_key_masked || '未设置'}`;
    key.value = '';
    key.disabled = clear.checked = test.disabled = false;
    const paths = `Streamable HTTP MCP：${location.origin}${status.mcp_endpoint_path}\n健康探针：${location.origin}${status.mcp_health_path}`;
    $('aa-paths').textContent = paths;
    const tools = status.mcp_tools.map(tool => `${tool.name}：${tool.summary}`);
    $('aa-tools').replaceChildren(...tools.map(text => {
      const item = document.createElement('li');
      item.textContent = text;
      return item;
    }));
    summary = [paths, ...tools].join('\n');
    $('aa-copy').disabled = false;
  }

  async function request(action, body) {
    if (busy) return;
    busy = settings.disabled = true;
    const loading = action === 'status';
    const testing = action === 'test';
    report(loading ? '正在读取配置…' : testing ? '正在测试已保存的配置…' : '正在保存…');
    try {
      const data = await api(`/api/v1/agentarts/${action}`, loading ? { cache: 'no-store' } : { method: 'POST', body });
      if (testing) {
        const connected = data?.ok === true && data.mode === 'cloud';
        const latency = Number.isFinite(data?.latency_ms) ? ` · ${data.latency_ms} ms` : '';
        report(`${connected ? '云端连通' : '未确认云端连通'}${latency}：${data?.detail || '未返回详情'}`, !connected);
      } else {
        render(data);
        report(loading ? '' : '配置已保存，可测试云端连通性。');
      }
    } catch {
      report(loading ? '配置服务暂不可用，请关闭后重试。' : testing ? '测试请求失败，无法确认云端连通性。' : '未确认保存成功，请重新打开核对配置。', true);
    } finally {
      busy = false;
      settings.disabled = loading && $('aa-copy').disabled;
    }
  }

  trigger.addEventListener('click', () => {
    modal.showModal();
    $('aa-copy-result').textContent = '';
    if (!busy) {
      $('aa-copy').disabled = true;
      request('status');
    }
  });
  modal.addEventListener('close', () => { key.value = ''; });
  clear.addEventListener('change', () => {
    key.disabled = clear.checked;
    if (clear.checked) key.value = '';
  });
  settings.addEventListener('input', () => {
    test.disabled = true;
    report('请先保存修改，再测试云端连通性。');
  });
  $('agentarts-form').addEventListener('submit', event => {
    event.preventDefault();
    request('config', JSON.stringify({
      endpoint: $('aa-endpoint').value.trim(), app_id: $('aa-app').value.trim(),
      api_key: clear.checked ? '' : key.value.trim(), clear_api_key: clear.checked,
    }));
  });
  test.addEventListener('click', () => request('test'));
  $('aa-copy').addEventListener('click', async () => {
    try {
      await navigator.clipboard.writeText(summary);
      $('aa-copy-result').textContent = '已复制 MCP 配置摘要';
    } catch {
      $('aa-copy-result').textContent = '无法访问剪贴板，请手动复制入口和工具列表。';
    }
  });
  request('status');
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

function excelExportUrl(jobId = state.filterJobId) {
  return jobId ? `/api/v1/export/excel?job_id=${encodeURIComponent(jobId)}` : '/api/v1/export/excel';
}

function renderSidebar() {
  const exportExcelLink = $('btn-export-excel');
  if (exportExcelLink) exportExcelLink.href = excelExportUrl(state.filterJobId);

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
    empty.textContent = '暂无候选人，请调整筛选或拖入简历。';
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

    const pending = counts.claim_only + counts.missing;
    sub.textContent = [jobName, c.profile?.interview_round, pending ? `${pending} 项待确认` : ''].filter(Boolean).join(' · ');
    card.append(top, sub);
    card.addEventListener('click', () => selectCandidate(c.id));
    container.append(card);
  }
}

async function selectCandidate(id, { keepTab = false } = {}) {
  const changed = state.selectedId !== id;
  state.selectedId = id;
  state.selected = await api(`/api/v1/candidates/${encodeURIComponent(id)}`);
  if (changed) {
    $('cand-profile-edit').hidden = true;
    $('iv-details').open = false;
    $('bonus-strengths-box').open = false;
    document.querySelector('.ws-detail-pane').scrollTop = 0;
  }
  if (!keepTab) {
    const tabMap = { resume_review: 'review', interview: 'interview', decision: 'decision', learning_plan: 'plan', archived: 'decision' };
    state.activeTab = tabMap[state.selected.stage] || 'review';
  }
  const apply = () => {
    renderCandidateList();
    renderDetail();
  };
  if (changed) smoothTransition(apply, 'fade');
  else apply();
}

function setActiveTab(tab, animate = false) {
  const prevIdx = TAB_ORDER.indexOf(state.activeTab);
  const nextIdx = TAB_ORDER.indexOf(tab);
  const apply = () => {
    state.activeTab = tab;
    for (const btn of document.querySelectorAll('.step-tab')) {
      const on = btn.dataset.tab === tab;
      btn.classList.toggle('active', on);
      btn.setAttribute('aria-selected', String(on));
    }
    for (const panel of document.querySelectorAll('.tab-panel')) {
      panel.hidden = panel.dataset.panel !== tab;
    }
  };
  if (animate && prevIdx !== nextIdx) {
    smoothTransition(apply, nextIdx > prevIdx ? 'forward' : 'back');
  } else {
    apply();
  }
}

function syncCandidateInList(candidate) {
  if (!candidate?.id) return;
  const idx = state.candidates.findIndex(item => item.id === candidate.id);
  if (idx >= 0) state.candidates[idx] = candidate;
}

function renderProfileBar(c) {
  const bar = $('cand-profile-bar');
  const chipsEl = $('cand-profile-chips');
  if (!bar || !chipsEl) return;
  const p = c?.profile || {};
  chipsEl.replaceChildren();

  const addChip = (html, cls = '') => {
    const span = document.createElement('span');
    span.className = `prof-chip ${cls}`.trim();
    span.innerHTML = html;
    chipsEl.append(span);
  };

  const firstEdu = [p.first_degree, p.first_school].filter(Boolean).join(' · ');
  if (firstEdu) addChip(`<b>一</b> ${escapeHtml(firstEdu)}`);

  const secondEdu = [p.second_degree, p.second_school].filter(Boolean).join(' · ');
  if (secondEdu) addChip(`<b>二</b> ${escapeHtml(secondEdu)}`);

  if (p.school_tier) addChip(escapeHtml(p.school_tier), 'tier');

  const majorText = [p.major, p.grad_year ? `${p.grad_year}届` : ''].filter(Boolean).join(' · ');
  if (majorText) addChip(escapeHtml(majorText), 'muted');

  if (p.interview_time) addChip(`面试：${escapeHtml(p.interview_time)}`, 'time');

  if (p.doc_url && /^https?:\/\//i.test(p.doc_url)) {
    const link = document.createElement('a');
    link.className = 'prof-chip link';
    link.href = p.doc_url;
    link.target = '_blank';
    link.rel = 'noopener noreferrer';
    link.textContent = '在线文档 ↗';
    chipsEl.append(link);
  }

  if (!chipsEl.children.length) addChip('学历院校待补充', 'muted');

  const roundSelect = $('prof-round-select');
  if (roundSelect) {
    const baseRounds = ['简历初筛', '一面', '二面', '终面', '实习', '已发意向', '暂不推进'];
    const currentRound = p.interview_round || '简历初筛';
    const options = baseRounds.includes(currentRound) ? baseRounds : [...baseRounds, currentRound];
    roundSelect.replaceChildren(...options.map(val => new Option(val, val)));
    roundSelect.value = currentRound;
  }

  if ($('prof-first-degree')) $('prof-first-degree').value = p.first_degree || '';
  if ($('prof-first-school')) $('prof-first-school').value = p.first_school || '';
  if ($('prof-second-degree')) $('prof-second-degree').value = p.second_degree || '';
  if ($('prof-second-school')) $('prof-second-school').value = p.second_school || '';
  if ($('prof-school-tier')) $('prof-school-tier').value = p.school_tier || '';
  if ($('prof-major')) $('prof-major').value = p.major || '';
  if ($('prof-interview-time')) $('prof-interview-time').value = p.interview_time || '';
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
  $('cand-subtitle').textContent = '';
  $('cand-name').title = `必要技能：${(job?.required_skills || []).join(' / ')} · 更新于 ${fmtTime(c.updated_at)}`;
  $('cand-decision-badge').hidden = c.human_decision === 'pending';

  const jobSelect = $('cand-job-select');
  if (jobSelect) {
    jobSelect.replaceChildren(...state.jobs.map(j => new Option(`岗位：${j.title}`, j.id)));
    jobSelect.value = c.job_id;
  }

  renderProfileBar(c);
  setActiveTab(state.activeTab);
  renderReviewTab(c);
  renderInterviewTab(c);
  renderDecisionTab(c, job);
  renderBonusStrengths(c);
  renderPlanTab(c);
}

const bonusPending = new Set();

function setBonusBusy(busy) {
  for (const control of $('bonus-strengths-box').querySelectorAll('input, button')) control.disabled = busy;
}

async function saveBonus(candidateId, strengths, adding = false) {
  if (bonusPending.has(candidateId)) return;
  bonusPending.add(candidateId);
  setBonusBusy(true);
  try {
    const updated = await api(`/api/v1/candidates/${encodeURIComponent(candidateId)}/strengths`, {
      method: 'POST', body: JSON.stringify({ strengths }),
    });
    if (state.selected?.id !== candidateId) return;
    state.selected.bonus_strengths = updated.bonus_strengths;
    if (adding) {
      $('bonus-form').reset();
      $('bonus-form').hidden = true;
    }
    showToast('额外优势已保存');
  } catch (error) {
    if (state.selected?.id === candidateId) showToast(`额外优势保存失败：${error.message}`, true);
  } finally {
    bonusPending.delete(candidateId);
    if (state.selected?.id === candidateId) renderBonusStrengths(state.selected);
  }
}

function renderBonusStrengths(candidate) {
  const box = $('bonus-strengths-box');
  if (!box) return;
  const items = candidate.bonus_strengths || [];
  if (box.dataset.candidate !== String(candidate.id)) {
    box.dataset.candidate = candidate.id;
    box.open = items.length > 0;
    $('bonus-form').reset();
    $('bonus-form').hidden = true;
  }
  const labels = items.filter(item => item.selected).map(item => item.label);
  $('bonus-count').textContent = `已纳入档案 ${labels.length} / ${items.length}`;
  $('bonus-recap').textContent = labels.length ? `已纳入档案 ${labels.length} 项（${labels.join('、')}）` : '暂未勾选额外优势';
  const sources = { evidence: '项目实证', claim: '简历自述', manual: '人工补记' };
  const list = $('bonus-list');
  list.replaceChildren();
  for (const item of items) {
    const row = document.createElement('div');
    row.className = 'bonus-row';
    row.innerHTML = `<label><input type="checkbox"><span class="badge primary">${escapeHtml(item.label)}</span></label>
      <span class="badge">${escapeHtml(sources[item.source])}</span><span class="bonus-quote">${escapeHtml(item.quote)}</span>`;
    const checkbox = row.querySelector('input');
    checkbox.checked = item.selected;
    checkbox.onchange = () => saveBonus(candidate.id, items.map(entry => entry === item ? { ...entry, selected: checkbox.checked } : entry));
    if (item.source === 'manual') {
      const remove = document.createElement('button');
      remove.type = 'button';
      remove.className = 'btn btn-xs';
      remove.textContent = '删除';
      remove.onclick = () => saveBonus(candidate.id, items.filter(entry => entry !== item));
      row.append(remove);
    }
    list.append(row);
  }
  setBonusBusy(bonusPending.has(candidate.id));
}

function renderReviewTab(c) {
  const review = c.review || { counts: { evidenced: 0, claim_only: 0, missing: 0 }, items: [], low_info_hints: [] };
  const order = ['claim_only', 'missing', 'evidenced'];
  const items = [...(review.items || [])].sort((first, second) =>
    order.indexOf(first.status_code) - order.indexOf(second.status_code));
  const cardsEl = $('review-summary-cards');
  cardsEl.replaceChildren();

  const cloudBox = $('cloud-insight-box');
  if (cloudBox) {
    const ci = review.cloud_insight;
    if (ci && (ci.summary || (ci.follow_ups && ci.follow_ups.length))) {
      cloudBox.hidden = false;
      const ms = Number.isFinite(ci.latency_ms) ? ` · ${ci.latency_ms} ms` : '';
      const qHtml = (ci.follow_ups || []).map(q =>
        `<li><span>${escapeHtml(q)}</span><button type="button" class="btn btn-xs" data-copy-cloud="${escapeHtml(q)}">复制</button></li>`
      ).join('');
      cloudBox.innerHTML = `
        <div class="cloud-insight-head">
          <strong>✨ 华为云 AgentArts 深度洞察与补充追问</strong>
          <span class="badge ok">已通过本地防伪合规校验${escapeHtml(ms)}</span>
        </div>
        ${ci.summary ? `<p>${escapeHtml(ci.summary)}</p>` : ''}
        ${qHtml ? `<ul class="cloud-insight-list">${qHtml}</ul>` : ''}
      `;
      for (const btn of cloudBox.querySelectorAll('[data-copy-cloud]')) {
        btn.onclick = async () => {
          try {
            await navigator.clipboard.writeText(btn.dataset.copyCloud);
            showToast('已复制云端 AI 追问问题');
          } catch {
            showToast('复制失败，请手动复制', true);
          }
        };
      }
    } else {
      cloudBox.hidden = true;
      cloudBox.replaceChildren();
    }
  }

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
  $('iv-details').dataset.notes = (iv.raw_notes || '').trim();
  $('iv-details').dataset.manual = 'false';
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
    <div><strong>岗位外额外优势：</strong><span id="bonus-recap"></span></div>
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

  $('plan-approver').value = plan.approved_by || c.decision_by || c.interview?.interviewer || 'HR 负责人';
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

function populateJobSelect(select, defaultLabel = '自动匹配最契合岗位') {
  if (!select) return;
  select.replaceChildren(new Option(defaultLabel, ''));
  for (const j of state.jobs) {
    select.append(new Option(j.title, j.id));
  }
  if (state.filterJobId) select.value = state.filterJobId;
}

function openCandModal() {
  populateJobSelect($('new-cand-job'), '自动匹配最契合岗位');
  $('new-cand-name').value = '';
  $('modal-resume-file').value = '';
  $('modal-resume-text').value = '';
  $('cand-modal').showModal();
}

function openImportModal() {
  populateJobSelect($('import-excel-job'), '自动匹配最契合岗位');
  populateJobSelect($('import-doc-job'), '自动匹配最契合岗位');
  if ($('import-excel-file')) $('import-excel-file').value = '';
  if ($('import-doc-url')) $('import-doc-url').value = '';
  if ($('import-doc-name')) $('import-doc-name').value = '';
  $('import-modal')?.showModal();
}

function renderDistribution(containerId, items, total) {
  const container = $(containerId);
  container.replaceChildren();
  const rows = Array.isArray(items) ? items : Object.entries(items || {}).map(([label, value]) => ({ label, ...value }));
  if (!total || !rows.length) {
    container.textContent = '暂无候选人数据';
    return;
  }
  const columns = containerId === 'analytics-funnel';
  const chart = document.createElement('div');
  chart.className = columns ? 'stage-columns' : 'pie-key';
  const colors = ['#285bd9', '#129889', '#efac42', '#a9b8cd'];
  const slices = [];
  let offset = 0;
  for (const { label, count, pct } of rows) {
    const row = document.createElement('div');
    const percentage = `${pct}%`;
    if (label.includes('合计') || label === '已通过面试') {
      row.className = 'chart-total';
      row.textContent = `${label}  ·  ${count} 人  ·  ${percentage}`;
      container.append(row);
      continue;
    }
    const color = colors[slices.length % colors.length];
    const mark = document.createElement('i');
    mark.setAttribute('aria-hidden', 'true');
    const title = document.createElement('span');
    title.textContent = label;
    const value = document.createElement('b');
    value.textContent = percentage;
    if (columns) {
      mark.style.height = `${100 * count / total}%`;
      const track = document.createElement('div');
      track.append(mark);
      row.append(value, track, title, `${count} 人`);
    } else {
      mark.style.background = color;
      slices.push(`${color} ${100 * offset / total}% ${100 * (offset + count) / total}%`);
      offset += count;
      row.append(mark, title, `${count} 人`, value);
    }
    chart.append(row);
  }
  container.prepend(chart);
  if (!columns) {
    const pie = document.createElement('div');
    pie.className = 'distribution-pie';
    pie.setAttribute('aria-hidden', 'true');
    pie.style.background = `conic-gradient(${slices.join(',')})`;
    container.prepend(pie);
  }
}

let analyticsRequest = 0;
async function loadAnalytics(jobId = '') {
  const exportBtn = $('btn-analytics-export-excel');
  if (exportBtn) exportBtn.href = excelExportUrl(jobId);

  const query = jobId ? `?job_id=${encodeURIComponent(jobId)}` : '';
  const request = ++analyticsRequest;
  const grid = $('analytics-modal').querySelector('.analytics-grid');
  grid.hidden = true;
  $('analytics-total').textContent = '正在汇总…';
  const data = await api(`/api/v1/analytics${query}`, { cache: 'no-store' }).catch(error => {
    if (request === analyticsRequest) $('analytics-total').textContent = `统计加载失败：${error.message}`;
  });
  if (!data || request !== analyticsRequest) return;
  grid.hidden = false;
  const totalEl = $('analytics-total');
  if (totalEl) {
    const jobTitle = jobId ? (jobById(jobId)?.title || '当前岗位') : '全部岗位';
    totalEl.textContent = `${jobTitle} · 共 ${data.total_candidates ?? 0} 位候选人`;
  }
  renderDistribution('analytics-school-tiers', data.school_tiers, data.total_candidates);
  renderDistribution('analytics-education', data.education, data.total_candidates);
  renderDistribution('analytics-funnel', data.funnel, data.total_candidates);
  const noticeEl = $('analytics-compliance');
  if (noticeEl) {
    noticeEl.textContent = data.compliance_notice || '本统计仅作客观人才结构与招聘进度盘点，不计算综合评分、不排名、不作为自动淘汰依据。';
  }
}

async function openAnalyticsModal() {
  populateJobSelect($('analytics-job-filter'), '全部岗位');
  const modal = $('analytics-modal');
  if (!modal) return;
  modal.showModal();
  try {
    await loadAnalytics($('analytics-job-filter')?.value || '');
  } catch (err) {
    showToast(`统计加载失败：${err.message}`, true);
  }
}

async function showImported(candidate) {
  if (!candidate?.id) return loadDashboard();
  state.search = $('search-input').value = '';
  state.filterStage = '';
  if (state.filterJobId !== candidate.job_id) state.filterJobId = '';
  state.selectedId = candidate.id;
  state.activeTab = 'review';
  await loadDashboard();
  $('candidate-list').querySelector('.active')?.scrollIntoView({ block: 'nearest' });
}

async function uploadResume({ file, rawText, jobId, name }) {
  const form = new FormData();
  if (file) form.append('file', file);
  if (rawText) form.append('raw_text', rawText);
  if (jobId) form.append('job_id', jobId);
  if (name) form.append('name', name);
  const response = await fetch('/api/v1/candidates/scan', { method: 'POST', body: form });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.detail || data.error || `HTTP ${response.status}`);
  return data;
}

async function scanAndCreateCandidate(input) {
  await withAiWorking({ title: '正在建档并核查简历…' }, async () => {
    const data = await uploadResume(input);
    await showImported(data.candidate);
    showToast(`已为「${data.candidate.name}」建档并完成核查${engineNotice(data)}`);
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
  $('iv-details').oninput = () => { $('iv-details').dataset.manual = 'true'; };
  $('bonus-add')?.addEventListener('click', event => {
    event.preventDefault();
    const box = $('bonus-strengths-box');
    const form = $('bonus-form');
    form.hidden = box.open && !form.hidden;
    box.open = true;
    if (!form.hidden) form.elements.label.focus();
  });
  $('bonus-form')?.addEventListener('submit', event => {
    event.preventDefault();
    const fields = event.currentTarget.elements;
    const candidate = state.selected;
    const item = {
      id: `manual-${crypto.getRandomValues(new Uint32Array(4)).join('-')}`, source: 'manual', selected: true, note: '',
      label: fields.label.value.trim(), quote: fields.quote.value.trim(),
    };
    saveBonus(candidate.id, [...(candidate.bonus_strengths || []), item], true);
  });
  for (const btn of $('stage-nav').querySelectorAll('.nav-item')) {
    btn.addEventListener('click', () => {
      state.filterStage = btn.dataset.stage;
      state.filterJobId = '';
      loadDashboard();
    });
  }
  for (const btn of document.querySelectorAll('.step-tab')) {
    btn.addEventListener('click', () => setActiveTab(btn.dataset.tab, true));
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
  $('workspace-tools').addEventListener('click', event => {
    if (event.target.closest('button, a')) $('workspace-tools').hidePopover();
  });
  $('toggle-filters').onclick = event => {
    const filters = $('filters');
    filters.hidden = !filters.hidden;
    event.currentTarget.setAttribute('aria-expanded', String(!filters.hidden));
    event.currentTarget.textContent = filters.hidden ? '筛选' : '收起筛选';
  };
  $('start-interview').onclick = () => {
    setActiveTab('interview', true);
    setTimeout(() => $('iv-quick-notes').focus(), 220);
  };
  $('btn-cloud-insight')?.addEventListener('click', async () => {
    if (!state.selected) return;
    try {
      const data = await withAiWorking({
        title: '正在调用华为云 AgentArts 深度分析…',
        steps: ['正在将核查原句发送至 AgentArts 工作流…', '正在对云端返回执行本地防伪与红线校验…'],
      }, () => api(`/api/v1/candidates/${encodeURIComponent(state.selected.id)}/cloud-insight`, { method: 'POST' }));
      if (data.engine_meta?.cloud_used) {
        state.selected = data.candidate;
        syncCandidateInList(state.selected);
        smoothTransition(() => renderDetail(), 'fade');
        showToast(`云端深度分析已更新（${data.engine_meta.latency_ms ?? 0} ms）`);
      } else {
        showToast(`云端未生效（已自动使用本地引擎）：${data.engine_meta?.reason || '请检查 AgentArts 网络连通性与工作流输出格式'}`, true);
      }
    } catch (err) {
      showToast(`云端分析调用失败：${err.message}`, true);
    }
  });
  $('btn-top-new-cand')?.addEventListener('click', openCandModal);
  $('btn-empty-add').addEventListener('click', openCandModal);
  $('btn-open-paste')?.addEventListener('click', openCandModal);
  $('btn-open-import')?.addEventListener('click', openImportModal);
  $('btn-open-analytics')?.addEventListener('click', openAnalyticsModal);

  async function importSampleRoster() {
    try {
      const data = await withAiWorking({
        title: '正在导入 6 位示例候选人档案…',
        steps: ['正在自动提取 985/211 学历与阶段…', '正在完成原句核查与数据统计…'],
      }, async () => {
        const form = new FormData();
        if (state.filterJobId) form.append('job_id', state.filterJobId);
        const res = await fetch('/api/v1/import/excel/sample', { method: 'POST', body: form });
        const payload = await res.json().catch(() => ({}));
        if (!res.ok) throw new Error(payload.detail || payload.error || `HTTP ${res.status}`);
        return payload;
      });
      $('import-modal')?.close();
      await showImported(data.candidates?.[0]);
      showToast(`已一键导入 ${data.imported_count ?? 6} 份示例档案，可点顶部「数据统计」查看饼图与柱状图`);
    } catch (err) {
      showToast(`导入示例失败：${err.message}`, true);
    }
  }
  $('btn-empty-sample')?.addEventListener('click', importSampleRoster);
  $('btn-import-sample')?.addEventListener('click', importSampleRoster);

  const JOB_PRESETS = {
    'backend-go': {
      title: 'Go 微服务后端工程师',
      dept: '基础架构部',
      skills: 'Go, Kubernetes, PostgreSQL, Redis, Docker, 单元测试',
      jd: '负责高并发 Go 微服务研发与容器化部署，熟悉 PostgreSQL / Redis 性能优化，具备单元测试与排障习惯。',
    },
    'frontend-react': {
      title: '前端研发工程师（React / TS）',
      dept: '体验技术部',
      skills: 'TypeScript, React, CSS, 性能优化, 单元测试, Git',
      jd: '负责企业级 Web 工作台与组件库建设，熟练掌握 TypeScript、React 及前端性能优化与自动化测试。',
    },
    'ai-agent': {
      title: 'AI Agent 应用工程师',
      dept: 'AI 创新实验室',
      skills: 'Python, MCP, Prompt 设计, RAG, 评估测试, FastAPI',
      jd: '负责企业级 AI Agent 工作流与 MCP 工具接入，设计高可靠 Prompt、RAG 检索与确定性评估测试集。',
    },
    product: {
      title: 'AI 产品经理',
      dept: '产品设计部',
      skills: '需求分析, 指标口径, 实验设计, SQL, 原型设计',
      jd: '负责 AI 效率工具需求拆解与体验优化，能用 SQL 与 A/B 实验设计验证功能留存与提效成果。',
    },
  };
  for (const btn of document.querySelectorAll('[data-job-preset]')) {
    btn.addEventListener('click', () => {
      const preset = JOB_PRESETS[btn.dataset.jobPreset];
      if (!preset) return;
      $('job-title').value = preset.title;
      $('job-dept').value = preset.dept;
      $('job-skills').value = preset.skills;
      $('job-jd').value = preset.jd;
      showToast(`已套用「${preset.title}」模板，可直接点保存岗位`);
    });
  }
  $('btn-extract-skills')?.addEventListener('click', () => {
    const jd = ($('job-jd')?.value || '').trim();
    if (!jd) { showToast('请先在下方粘贴岗位 JD 内容', true); return; }
    const dict = [
      'Python', 'Go', 'Java', 'TypeScript', 'JavaScript', 'React', 'Vue', 'FastAPI', 'SQL',
      'PostgreSQL', 'MySQL', 'Redis', 'Docker', 'Kubernetes', 'Linux', 'Git', 'CI/CD',
      'MCP', 'RAG', 'Prompt 设计', 'PyTorch', '单元测试', '压测', '指标口径', '实验设计',
      '需求分析', '原型设计', '性能优化', '微服务', '数据分析',
    ];
    const found = dict.filter(skill => new RegExp(skill.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'), 'i').test(jd));
    if (!found.length) {
      showToast('未从 JD 中识别出常见技能词，请手动用逗号分隔填写 2~5 个关键词', true);
      return;
    }
    $('job-skills').value = found.join(', ');
    showToast(`已自动提取 ${found.length} 项技能：${found.join(' / ')}`);
  });

  for (const btn of document.querySelectorAll('[data-iv-preset]')) {
    btn.addEventListener('click', () => {
      $('iv-quick-notes').value = btn.dataset.ivPreset;
      showToast('已填入快捷面试纪要，可直接点「保存并前往人工判断」');
    });
  }
  for (const btn of document.querySelectorAll('[data-plan-preset]')) {
    btn.addEventListener('click', () => {
      $('plan-feedback').value = btn.dataset.planPreset;
      showToast('已填入快捷反馈，可直接点「人工审核生效」');
    });
  }
  for (const radio of document.querySelectorAll('input[name="human-decision"]')) {
    radio.addEventListener('change', () => {
      const reasonEl = $('dec-reason');
      if (!reasonEl || reasonEl.value.trim()) return;
      if (radio.value === 'passed') {
        reasonEl.value = '核心技能已有可核查项目证据，沟通思路清晰，缺口项可通过入职 30 天计划补齐。';
      } else if (radio.value === 'not_proceeding') {
        reasonEl.value = '当前岗位必要技能与过往实操方向差距较大，暂不推进并留档。';
      }
    });
  }
  $('analytics-job-filter')?.addEventListener('change', async e => {
    try {
      await loadAnalytics(e.target.value);
    } catch (err) {
      showToast(`统计刷新失败：${err.message}`, true);
    }
  });

  $('btn-import-excel')?.addEventListener('click', async () => {
    const file = $('import-excel-file')?.files?.[0];
    if (!file) { showToast('请先选择 .xlsx 或 .csv 台账文件', true); return; }
    try {
      const data = await withAiWorking({
        title: '正在批量解析学生档案…',
        steps: ['正在读取 Excel / CSV 台账字段…', '正在自动提取学历院校与技能经历…', '正在生成事实核查并刷新台账…'],
      }, async () => {
        const form = new FormData();
        form.append('file', file);
        const jobId = $('import-excel-job')?.value;
        if (jobId) form.append('job_id', jobId);
        const res = await fetch('/api/v1/import/excel', { method: 'POST', body: form });
        const payload = await res.json().catch(() => ({}));
        if (!res.ok) throw new Error(payload.detail || payload.error || `HTTP ${res.status}`);
        return payload;
      });
      $('import-modal')?.close();
      if ($('import-excel-file')) $('import-excel-file').value = '';
      await showImported(data.candidates?.[0]);
      const imported = data.imported_count ?? data.candidates?.length ?? 0;
      const skipped = data.skipped_count ? `（跳过 ${data.skipped_count} 条）` : '';
      showToast(`已成功批量导入 ${imported} 条学生档案${skipped}`);
    } catch (err) {
      showToast(`批量导入失败：${err.message}`, true);
    }
  });

  $('btn-import-doc')?.addEventListener('click', async () => {
    const url = $('import-doc-url')?.value.trim();
    if (!url) { showToast('请输入公开在线文档链接', true); return; }
    try {
      const data = await withAiWorking({
        title: '正在抓取并解析在线文档…',
        steps: ['正在拉取在线文档公开内容…', '正在提取姓名、学历院校与项目证据…', '正在完成事实核查并建档…'],
      }, () => api('/api/v1/import/online-doc', {
        method: 'POST',
        body: JSON.stringify({
          url,
          ...($('import-doc-job')?.value ? { job_id: $('import-doc-job').value } : {}),
          ...($('import-doc-name')?.value.trim() ? { name: $('import-doc-name').value.trim() } : {}),
        }),
      }));
      $('import-modal')?.close();
      await showImported(data.candidate);
      const docTitle = data.doc?.title ? `「${data.doc.title}」` : '';
      showToast(`已从在线文档${docTitle}抓取建档「${data.candidate?.name || '候选人'}」`);
    } catch (err) {
      showToast(`在线文档建档失败：${err.message}`, true);
    }
  });

  $('prof-round-select')?.addEventListener('change', async e => {
    if (!state.selected) return;
    const round = e.target.value;
    try {
      state.selected = await api(`/api/v1/candidates/${encodeURIComponent(state.selected.id)}/profile`, {
        method: 'PATCH',
        body: JSON.stringify({ interview_round: round }),
      });
      syncCandidateInList(state.selected);
      renderCandidateList();
      renderProfileBar(state.selected);
      showToast(`已更新当前阶段为「${round}」`);
    } catch (err) {
      renderProfileBar(state.selected);
      showToast(`阶段更新失败：${err.message}`, true);
    }
  });

  $('btn-edit-profile')?.addEventListener('click', () => {
    const form = $('cand-profile-edit');
    if (!form) return;
    form.hidden = !form.hidden;
    if (!form.hidden && state.selected) renderProfileBar(state.selected);
  });

  $('btn-cancel-profile')?.addEventListener('click', () => {
    const form = $('cand-profile-edit');
    if (form) form.hidden = true;
    if (state.selected) renderProfileBar(state.selected);
  });

  $('cand-profile-edit')?.addEventListener('submit', async e => {
    e.preventDefault();
    if (!state.selected) return;
    try {
      state.selected = await api(`/api/v1/candidates/${encodeURIComponent(state.selected.id)}/profile`, {
        method: 'PATCH',
        body: JSON.stringify({
          first_degree: $('prof-first-degree')?.value.trim() || '',
          first_school: $('prof-first-school')?.value.trim() || '',
          second_degree: $('prof-second-degree')?.value.trim() || '',
          second_school: $('prof-second-school')?.value.trim() || '',
          school_tier: $('prof-school-tier')?.value.trim() || '',
          major: $('prof-major')?.value.trim() || '',
          interview_time: $('prof-interview-time')?.value.trim() || '',
        }),
      });
      syncCandidateInList(state.selected);
      renderCandidateList();
      renderProfileBar(state.selected);
      $('cand-profile-edit').hidden = true;
      showToast('个人档案已保存');
    } catch (err) {
      showToast(`档案保存失败：${err.message}`, true);
    }
  });

  $('iv-record-file')?.addEventListener('change', async e => {
    const file = e.target.files?.[0];
    if (!file || !state.selected) {
      e.target.value = '';
      return;
    }
    try {
      const data = await withAiWorking({
        title: '正在提取面试官一手记录并整理四维报告…',
        steps: ['正在解析面试记录表原文…', '正在抽取四维评价、面试轮次与时间…'],
      }, async () => {
        const form = new FormData();
        form.append('file', file);
        const res = await fetch(`/api/v1/candidates/${encodeURIComponent(state.selected.id)}/interview/import`, {
          method: 'POST',
          body: form,
        });
        const payload = await res.json().catch(() => ({}));
        if (!res.ok) throw new Error(payload.detail || payload.error || `HTTP ${res.status}`);
        return payload;
      });

      if (data.candidate) {
        state.selected = data.candidate;
        syncCandidateInList(state.selected);
      }
      renderCandidateList();
      renderDetail();

      const ext = data.extracted || {};
      if (ext.interviewer) $('iv-interviewer').value = ext.interviewer;
      if (ext.raw_notes && $('iv-quick-notes')) $('iv-quick-notes').value = ext.raw_notes;
      if (ext.expression_logic) $('iv-expression').value = ext.expression_logic;
      if (ext.project_thinking) $('iv-project').value = ext.project_thinking;
      if (ext.framework_usage) $('iv-framework').value = ext.framework_usage;
      if (ext.fundamentals) $('iv-fundamentals').value = ext.fundamentals;
      if (ext.risk_or_gap_notes) $('iv-gaps').value = ext.risk_or_gap_notes;
      $('iv-details').dataset.notes = $('iv-quick-notes').value.trim();

      $('iv-details').open = true;
      showToast('已导入一手面试记录表，四维报告与面试档案已同步更新' + engineNotice(data));
    } catch (err) {
      showToast(`导入面试记录表失败：${err.message}`, true);
    } finally {
      e.target.value = '';
    }
  });

  $('btn-goto-decision').addEventListener('click', () => setActiveTab('decision'));

  // Batch file upload & drag-and-drop resume scanning
  async function scanFilesBatch(fileList) {
    const files = [...(fileList || [])].filter(Boolean);
    if (!files.length) return;
    try {
      if (files.length === 1) return await scanAndCreateCandidate({ file: files[0], jobId: state.filterJobId });
      const errors = [];
      let firstCandidate;
      let cloudCount = 0;
      const jobId = state.filterJobId;
      await withAiWorking({ title: '正在批量建档…' }, async () => {
        for (const [index, file] of files.entries()) {
          $('ai-working-sub').textContent = `${index + 1} / ${files.length} · ${file.name}`;
          try {
            const result = await uploadResume({ file, jobId });
            firstCandidate ??= result.candidate;
            if (result.engine_meta?.cloud_used) cloudCount++;
          } catch (error) {
            errors.push(`${file.name}：${error.message}`);
          }
        }
        if (firstCandidate) await showImported(firstCandidate);
      });
      const message = `已建档 ${files.length - errors.length}/${files.length} 份`;
      showToast(message + (cloudCount ? ` · ${cloudCount} 份${cloudNotice}` : '') + (errors.length ? ` · 失败：${errors[0]}` : ''), !!errors.length);
    } catch (error) {
      showToast(error.message, true);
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
      details.dataset.notes = rawNotes;
      details.dataset.manual = 'false';
      details.open = true;
      showToast('已生成报告草稿，请核对后保存' + engineNotice(draft));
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
    const candidateId = state.selected.id;
    const details = $('iv-details');
    const rawNotes = $('iv-quick-notes')?.value.trim() || '';
    const allEmpty = ![$('iv-expression').value, $('iv-project').value, $('iv-framework').value, $('iv-fundamentals').value, $('iv-gaps').value]
      .some(v => v.trim());
    const changed = rawNotes !== details.dataset.notes;
    const existing = state.selected.interview;
    const preserve = details.dataset.manual === 'true' || Boolean(existing && existing.raw_notes?.trim() === details.dataset.notes);
    if (changed && !allEmpty && (preserve || !rawNotes)) {
      details.open = true;
      if (!confirm('纪要已修改。保留现有四维报告并保存？取消后可点「预览整理结果」重新生成。')) return;
    }
    $('btn-save-interview').disabled = true;
    try {
      let notice = '';
      if (rawNotes && (allEmpty || (changed && !preserve))) {
        const draft = await api(`/api/v1/candidates/${encodeURIComponent(candidateId)}/interview/draft`, {
          method: 'POST',
          body: JSON.stringify({ raw_notes: rawNotes, interviewer: $('iv-interviewer').value.trim() }),
        });
        if (candidateId !== state.selectedId || rawNotes !== $('iv-quick-notes').value.trim()) return;
        details.dataset.notes = rawNotes;
        notice = engineNotice(draft);
        $('iv-interviewer').value = draft.interviewer || '';
        $('iv-expression').value = draft.expression_logic || '';
        $('iv-project').value = draft.project_thinking || '';
        $('iv-framework').value = draft.framework_usage || '';
        $('iv-fundamentals').value = draft.fundamentals || '';
        $('iv-gaps').value = draft.risk_or_gap_notes || '';
      }
      const checked_skills = [...$('interview-checklist-wrap').querySelectorAll('input:checked')].map(i => i.value);
      const saved = await api(`/api/v1/candidates/${encodeURIComponent(candidateId)}/interview`, {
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
      if (candidateId !== state.selectedId) return;
      state.selected = saved;
      syncCandidateInList(saved);
      if (state.filterStage !== state.selected.stage) state.filterStage = '';
      smoothTransition(() => {
        setActiveTab('decision', false);
        renderDetail();
      }, 'forward');
      loadDashboard({ keepSelected: true });
      showToast('面试报告已保存，已平滑进入人工决定' + notice);
    } catch (err) {
      showToast(err.message, true);
    } finally {
      $('btn-save-interview').disabled = false;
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
      if (state.filterStage !== state.selected.stage) state.filterStage = '';
      const passed = state.selected.human_decision === 'passed';
      if (passed && !state.selected.learning_plan?.items?.length) {
        state.selected = await api(`/api/v1/candidates/${encodeURIComponent(state.selected.id)}/learning-plan`, { method: 'POST' });
      }
      syncCandidateInList(state.selected);
      smoothTransition(() => {
        if (passed) setActiveTab('plan', false);
        renderDetail();
      }, passed ? 'forward' : 'fade');
      loadDashboard({ keepSelected: true });
      showToast(passed
        ? '已确认通过面试，并自动生成入职培养计划草稿'
        : '人工判断已保存并写入审计留痕');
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
  bindAgentArts();
  bindEvents();
  loadDashboard().catch(err => showToast(`加载失败：${err.message}`, true));
}
