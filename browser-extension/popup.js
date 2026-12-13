const defaultServer = 'http://127.0.0.1:8812';

function localServer(value) {
  const address = value.trim().replace(/\/$/, '');
  if (!/^http:\/\/(127\.0\.0\.1|localhost)(:\d+)?$/.test(address)) {
    throw new Error('请使用 http://127.0.0.1:8812 或 http://localhost:8812');
  }
  return address;
}

async function request(server, path, options = {}) {
  const response = await fetch(localServer(server) + '/api/v1/' + path, {
    ...options, redirect: 'error', signal: AbortSignal.timeout(30000)
  });
  if (!response.ok) throw new Error(`服务返回 HTTP ${response.status}`);
  return response.json();
}

async function relay({type, config, cards, name, text}) {
  const {server, job_id, min_matches, must_have_skills} = config;
  if (type === 'screen') {
    const data = await request(server, 'extension/screen', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({job_id, min_matches, must_have_skills, cards})
    });
    return {results: data.results};
  }
  const body = new FormData();
  body.set('raw_text', text);
  body.set('job_id', job_id);
  body.set('name', name);
  await request(server, 'candidates/scan', {method: 'POST', body});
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
  const status = message => { field('status').textContent = message; };
  let {config = {}} = await chrome.storage.local.get('config');
  server.value = config.server || defaultServer;
  mode.value = config.mode || 'fold';
  let jobs = [], revision = 0;

  function save() {
    if (!job.value || !minimum.validity.valid) return;
    config = {server: localServer(server.value), job_id: job.value, mode: mode.value,
      min_matches: minimum.valueAsNumber,
      must_have_skills: Array.from(skills.querySelectorAll(':checked'), input => input.value)};
    return chrome.storage.local.set({config});
  }

  function showJob() {
    const required = jobs[job.selectedIndex]?.required_skills || [];
    const same = config.job_id === job.value && config.server === localServer(server.value);
    minimum.max = required.length;
    minimum.value = Math.min(
      required.length,
      same && Number.isFinite(config.min_matches) ? config.min_matches : 1
    );
    skills.replaceChildren();
    for (const skill of required) {
      const label = document.createElement('label');
      const input = document.createElement('input');
      input.type = 'checkbox';
      input.value = skill;
      input.checked = Boolean(
        same && Array.isArray(config.must_have_skills) && config.must_have_skills.includes(skill)
      );
      label.textContent = skill;
      label.prepend(input);
      skills.append(label);
    }
    if (!required.length) skills.textContent = '该岗位暂无技能要求';
    save();
  }

  async function refresh() {
    const current = ++revision;
    scan.disabled = true;
    job.replaceChildren();
    skills.replaceChildren();
    status('正在获取岗位…');
    try {
      const data = await request(server.value, 'jobs');
      if (revision !== current) return;
      jobs = Array.isArray(data) ? data : (data.jobs || []);
      if (!jobs.length) throw new Error('请先在工作台创建岗位');
      for (const item of jobs) {
        const option = document.createElement('option');
        option.textContent = [item.title, item.department].filter(Boolean).join(' · ');
        option.value = item.id;
        option.selected = String(item.id) === config.job_id;
        job.append(option);
      }
      showJob();
      scan.disabled = false;
      status('扫描时将卡片文本发送至本机服务。');
    } catch (error) {
      if (revision === current) status(`无法获取岗位：${error.message}`);
    }
  }

  async function send(type) {
    try {
      if (type === 'scan') {
        if (!minimum.reportValidity()) return;
        if (skills.querySelectorAll(':checked').length > 20) return status('最多勾选 20 项核心技能');
        await save();
        status('正在扫描…');
      }
      const [tab] = await chrome.tabs.query({active: true, currentWindow: true});
      const reply = await chrome.tabs.sendMessage(tab.id, {type, config});
      status(reply.error || (type === 'reset' ? '已还原并停止扫描' : `已标注 ${reply.count} 张简历，持续监听新卡片`));
    } catch {
      status('请打开支持的招聘页或演示页，刷新页面后重试。');
    }
  }

  server.oninput = () => { revision++; scan.disabled = true; job.replaceChildren(); skills.replaceChildren(); };
  server.onchange = field('refresh').onclick = refresh;
  job.onchange = showJob;
  skills.onchange = minimum.onchange = mode.onchange = save;
  scan.onclick = () => send('scan');
  field('reset').onclick = () => send('reset');
  refresh();
}
