const defaultServer = 'http://127.0.0.1:8812';

const BUILTIN_JOBS = [
  {
    id: 'job-backend-python',
    title: 'Python 后端研发工程师',
    department: '内置预设',
    required_skills: ['Python', 'FastAPI', 'SQL', 'Docker', '单元测试'],
  },
  {
    id: 'job-data-analyst',
    title: '数据分析师（商业增长）',
    department: '内置预设',
    required_skills: ['SQL', 'Python', '指标口径', '实验设计'],
  },
  {
    id: 'job-ai-agent',
    title: 'AI 应用与工作流工程师',
    department: '内置预设',
    required_skills: ['Python', 'MCP', 'Prompt 设计', '评估测试', 'Git'],
  },
  {
    id: 'job-frontend-react',
    title: '前端研发工程师（React/TS）',
    department: '内置预设',
    required_skills: ['TypeScript', 'React', 'CSS', '性能优化', '单元测试'],
  },
];

const BONUS_SKILLS = [
  'Python', 'SQL', 'FastAPI', 'Docker', 'Kubernetes', 'Redis', 'PostgreSQL', 'Go', 'Java',
  'TypeScript', 'React', 'Vue', 'Linux', 'Git', 'CI/CD', '单元测试', '压测', 'MCP', 'PyTorch',
];
const OUTPUT_RE = /\d\s*(?:[%％倍万千]|ms(?![a-z]))|(?<![a-z0-9])P9[59](?![a-z0-9])|降低|提升|架构重构|开源|带教/i;

function escapeRegex(s) {
  return s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

function skillPattern(skill) {
  const clean = skill.trim();
  const esc = escapeRegex(clean);
  if (/^[A-Za-z0-9_+#.\-]+$/.test(clean)) {
    return new RegExp(`(?<![A-Za-z0-9_])${esc}(?![A-Za-z0-9_])`, 'i');
  }
  return new RegExp(esc, 'i');
}

function firstQuote(text, skill) {
  if (!text || !skill) return null;
  const pat = skillPattern(skill);
  for (const part of text.match(/[^。！？；\n\r]+[。！？；]?/g) || []) {
    if (pat.test(part)) return part.trim();
  }
  return null;
}

function screenLocally(config, cards) {
  const required = (config.required_skills || []).map(s => s.trim()).filter(Boolean);
  const mandatory = new Set((config.must_have_skills || []).map(s => s.trim().toLowerCase()).filter(Boolean));
  const effectiveMin = Math.min(Number.isFinite(config.min_matches) ? config.min_matches : 1, required.length);

  return (cards || []).map(card => {
    const text = card.text || '';
    const matched = required.filter(skill => skillPattern(skill).test(text));
    const missing = required.filter(skill => !matched.includes(skill));
    const evidence_quotes = matched
      .map(skill => ({skill, quote: firstQuote(text, skill)}))
      .filter(item => item.quote);

    const bonus_labels = [];
    for (const b of BONUS_SKILLS) {
      if (required.some(r => skillPattern(b).test(r))) continue;
      if (skillPattern(b).test(text)) bonus_labels.push(b);
      if (bonus_labels.length >= 2) break;
    }
    if (OUTPUT_RE.test(text)) bonus_labels.unshift('量化/工程产出');

    const matchedLower = new Set(matched.map(s => s.toLowerCase()));
    const meets = matched.length >= effectiveMin && [...mandatory].every(m => matchedLower.has(m));
    let status, status_label, reason;
    if (!meets || !matched.length) {
      status = 'mismatch';
      status_label = '建议折叠';
      reason = matched.length
        ? `仅命中 ${matched.join('、')}，未满足当前展示条件（可随时展开查看）。`
        : `当前卡片未提及所选技能（${required.join('、')}），已视觉折叠，可随时展开。`;
    } else if (!missing.length) {
      status = 'recommended';
      status_label = '推荐重点看';
      reason = `已命中全部 ${matched.length} 项关注技能，建议优先人工复核项目细节。`;
    } else {
      status = 'verify';
      status_label = '建议核实';
      reason = `已命中 ${matched.length}/${required.length} 项（${matched.join('、')}），待核实：${missing.join('、')}。`;
    }

    return {
      id: card.id,
      name: card.name || '',
      status,
      status_label,
      matched_skills: matched,
      missing_skills: missing,
      bonus_labels: bonus_labels.slice(0, 3),
      evidence_quotes,
      meets_view_filter: meets,
      should_fold: !meets,
      reason,
    };
  });
}

function localServer(value) {
  const address = (value || '').trim().replace(/\/$/, '');
  if (!/^http:\/\/(127\.0\.0\.1|localhost)(:\d+)?$/.test(address)) {
    throw new Error('请使用 http://127.0.0.1:8812 或 http://localhost:8812');
  }
  return address;
}

async function request(server, path, options = {}, timeoutMs = 4000) {
  const response = await fetch(localServer(server) + '/api/v1/' + path, {
    ...options, redirect: 'error', signal: AbortSignal.timeout(timeoutMs),
  });
  if (!response.ok) throw new Error(`服务返回 HTTP ${response.status}`);
  return response.json();
}

async function relay({type, config, cards, name, text}) {
  const {server, job_id, min_matches, must_have_skills} = config;
  if (type === 'screen') {
    if (config.use_server && server) {
      try {
        const data = await request(server, 'extension/screen', {
          method: 'POST', headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({job_id, min_matches, must_have_skills, cards}),
        }, 3500);
        if (Array.isArray(data.results)) return {results: data.results};
      } catch {
        // Gracefully fall back to standalone Chrome-side screening engine
      }
    }
    return {results: screenLocally(config, cards)};
  }
  const body = new FormData();
  body.set('raw_text', text);
  body.set('job_id', job_id || '');
  body.set('name', name || '');
  await request(server || defaultServer, 'candidates/scan', {method: 'POST', body}, 15000);
  return {ok: true};
}

if (typeof document === 'undefined') {
  chrome.runtime.onMessage.addListener((message, sender, reply) => {
    if (!sender.tab || !['screen', 'import'].includes(message.type)) return;
    relay(message).then(reply, error => reply({error: error.message}));
    return true;
  });
} else {
  initPopup();
}

async function initPopup() {
  const field = id => document.getElementById(id);
  const server = field('server'), job = field('job'), minimum = field('minimum');
  const mode = field('mode'), skills = field('skills'), scan = field('scan');
  const customSkills = field('custom-skills'), badge = field('engine-badge');
  const status = message => { field('status').textContent = message; };

  let {config = {}} = await chrome.storage.local.get('config');
  server.value = config.server || defaultServer;
  mode.value = config.mode || 'fold';
  let jobs = [...BUILTIN_JOBS];
  let serverOnline = false;

  function parseSkillsInput() {
    return customSkills.value.split(/[,，、\n]/).map(s => s.trim()).filter(Boolean);
  }

  function renderSkillCheckboxes(required, preserveChecked = false) {
    const prevChecked = preserveChecked
      ? new Set(Array.from(skills.querySelectorAll(':checked'), i => i.value))
      : new Set(config.must_have_skills || []);
    minimum.max = Math.max(1, required.length);
    minimum.value = Math.min(
      Math.max(1, required.length),
      Number.isFinite(config.min_matches) ? config.min_matches : 1,
    );
    skills.replaceChildren();
    for (const skill of required) {
      const label = document.createElement('label');
      const input = document.createElement('input');
      input.type = 'checkbox';
      input.value = skill;
      input.checked = prevChecked.has(skill);
      label.textContent = skill;
      label.prepend(input);
      skills.append(label);
    }
    if (!required.length) skills.textContent = '请在上方输入至少 1 个技能词';
  }

  function save() {
    const required = parseSkillsInput();
    if (!job.value) return;
    const minVal = Math.max(0, Math.min(required.length, Number(minimum.value) || 1));
    config = {
      server: server.value.trim() || defaultServer,
      use_server: serverOnline && !customSkills.dataset.edited,
      job_id: job.value,
      required_skills: required,
      mode: mode.value,
      min_matches: minVal,
      must_have_skills: Array.from(skills.querySelectorAll(':checked'), input => input.value),
    };
    return chrome.storage.local.set({config});
  }

  function renderJobsList() {
    job.replaceChildren();
    for (const item of jobs) {
      const option = document.createElement('option');
      option.textContent = [item.title, item.department].filter(Boolean).join(' · ');
      option.value = item.id;
      option.selected = String(item.id) === config.job_id;
      job.append(option);
    }
    if (!job.value && jobs.length) job.value = jobs[0].id;
    showJob(true);
  }

  function showJob(initial = false) {
    const current = jobs.find(j => String(j.id) === job.value) || jobs[0];
    const sameJob = initial && config.job_id === job.value && Array.isArray(config.required_skills) && config.required_skills.length;
    const required = sameJob ? config.required_skills : (current?.required_skills || []);
    customSkills.value = required.join(', ');
    delete customSkills.dataset.edited;
    renderSkillCheckboxes(required, false);
    scan.disabled = !required.length;
    save();
  }

  async function trySyncServer(manual = false) {
    if (manual) status('正在连接本地工作台同步岗位…');
    try {
      const data = await request(server.value, 'jobs', {}, 1800);
      const remoteJobs = Array.isArray(data) ? data : (data.jobs || []);
      if (remoteJobs.length) {
        jobs = remoteJobs;
        serverOnline = true;
        badge.textContent = '已联动工作台';
        badge.classList.add('synced');
        renderJobsList();
        if (manual) status(`已同步 ${remoteJobs.length} 个企业岗位`);
        return;
      }
    } catch {
      serverOnline = false;
      badge.textContent = 'Chrome 独立运行';
      badge.classList.remove('synced');
      if (manual) status('本地工作台未启动，已自动使用 Chrome 独立模式（可正常预筛）。');
    }
  }

  async function send(type) {
    try {
      if (type === 'scan') {
        const req = parseSkillsInput();
        if (!req.length) return status('请先在上方填写至少 1 个技能词');
        await save();
        status('正在预筛当前页面…');
      }
      const [tab] = await chrome.tabs.query({active: true, currentWindow: true});
      const reply = await chrome.tabs.sendMessage(tab.id, {type, config});
      status(reply.error || (type === 'reset' ? '已还原全部卡片' : `已完成预筛：标注 ${reply.count} 份简历`));
    } catch {
      status('请打开 BOSS直聘 / 猎聘 / 智联 / 51job / 拉勾 / 脉脉 / 牛客 或演示页后重试。');
    }
  }

  // Boot immediately with built-in jobs so Chrome extension works in 0ms without uvicorn!
  renderJobsList();
  status('直接点击下方按钮即可预筛（无需启动本地服务）');
  trySyncServer(false);

  field('refresh').onclick = () => trySyncServer(true);
  job.onchange = () => showJob(false);
  customSkills.oninput = () => {
    customSkills.dataset.edited = '1';
    const req = parseSkillsInput();
    renderSkillCheckboxes(req, true);
    scan.disabled = !req.length;
    save();
  };
  skills.onchange = minimum.onchange = mode.onchange = save;
  scan.onclick = () => send('scan');
  field('reset').onclick = () => send('reset');
}
