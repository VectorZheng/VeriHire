(() => {
  const selector = '.recommend-card-wrapper,.candidate-card,.geek-item,.resume-card,.talent-card,article[class*="candidate"],[class*="resume-item"]';
  const entries = new Map();
  let session, timer;

  function findCards() {
    const explicit = document.querySelectorAll('[data-verihire-card]');
    if (explicit.length) return [...explicit];
    return [...document.querySelectorAll(selector)].filter(card => !card.parentElement?.closest(selector));
  }

  function readText(card) {
    const copy = card.cloneNode(true);
    copy.querySelectorAll('.vh-panel,script,style,template,noscript,button,[hidden],[aria-hidden="true"]').forEach(node => node.remove());
    const walker = document.createTreeWalker(copy, NodeFilter.SHOW_TEXT);
    const parts = [];
    while (walker.nextNode()) parts.push(walker.currentNode.textContent.trim());
    return parts.filter(Boolean).join('\n');
  }

  function add(parent, tag, style, text) {
    const node = document.createElement(tag);
    node.className = style;
    node.textContent = text;
    if (tag === 'button') node.type = 'button';
    parent.append(node);
    return node;
  }

  function clear(card) {
    entries.get(card)?.panel?.remove();
    card.classList.remove('vh-folded', 'vh-card-recommended', 'vh-card-verify', 'vh-card-mismatch');
    entries.delete(card);
  }

  function reset() {
    session = null;
    clearTimeout(timer);
    observer.disconnect();
    for (const card of entries.keys()) clear(card);
  }

  async function call(message) {
    const reply = await chrome.runtime.sendMessage(message);
    if (reply.error) throw new Error(reply.error);
    return reply;
  }

  function render(entry, result, config) {
    const {card, text} = entry;
    const panel = document.createElement('div');
    entry.panel = panel;
    panel.className = 'vh-panel';
    for (const event of ['click','mousedown','mouseup','pointerdown','pointerup','keydown','keyup']) {
      panel.addEventListener(event, action => action.stopPropagation());
    }
    const missing = result.missing_skills.join('、') || '无';
    const status = result.status || (result.meets_view_filter === false ? 'mismatch' : 'verify');
    const statusLabel = result.status_label || (status === 'recommended' ? '推荐重点看' : status === 'verify' ? '建议核实' : '建议折叠');
    const shouldFold = result.should_fold ?? (result.meets_view_filter === false);
    function expand() {
      panel.replaceChildren();
      panel.classList.remove('vh-summary');
      card.classList.remove('vh-folded', 'vh-card-recommended', 'vh-card-verify', 'vh-card-mismatch');
      card.classList.add(`vh-card-${status}`);
      card.prepend(panel);
      add(panel, 'strong', 'vh-brand', 'VeriHire');
      add(panel, 'span', `vh-status vh-status-${status}`, statusLabel);
      const hits = result.matched_skills;
      add(panel, 'span', 'vh-hit', `命中 ${hits.length}/${hits.length + result.missing_skills.length} ${hits.join('、') || '无'}`);
      add(panel, 'span', 'vh-missing', `待核实 ${missing}`);
      if (result.bonus_labels?.length) add(panel, 'span', 'vh-bonus', `额外亮点 ${result.bonus_labels.join('、')}`);
      const firstQuote = result.evidence_quotes?.[0];
      if (firstQuote?.quote) add(panel, 'span', 'vh-evidence', `依据(${firstQuote.skill})：「${firstQuote.quote.slice(0, 60)}」`);
      const button = add(panel, 'button', 'vh-action', '导入 VeriHire 工作台');
      button.onclick = async event => {
        event.preventDefault();
        if (!event.isTrusted || button.disabled) return;
        if (readText(card) !== text) return schedule();
        button.disabled = true;
        button.textContent = '导入中…';
        const name = card.dataset.verihireName || card.dataset.name || card.querySelector('[data-name],.candidate-name,.geek-name,.resume-name')?.textContent.trim() || '';
        try {
          await call({type: 'import', config, text, name: name.slice(0, 80)});
          button.textContent = '已导入工作台';
          const link = add(panel, 'a', 'vh-link', '打开工作台 ↗');
          link.href = config.server + '/workspace';
          link.target = '_blank';
          link.rel = 'noopener noreferrer';
        } catch (error) {
          button.textContent = '导入失败（需启动本地工作台）';
          button.title = error.message;
          button.disabled = false;
        }
      };
    }
    if (config.mode !== 'fold' || !shouldFold) return expand();
    panel.classList.add('vh-summary');
    add(panel, 'span', `vh-status vh-status-${status}`, statusLabel);
    add(panel, 'span', 'vh-reason', `已按岗位能力要求暂时折叠 · 待核实：${missing}`);
    add(panel, 'button', 'vh-action', '展开查看').onclick = event => {
      event.preventDefault();
      expand();
    };
    card.before(panel);
    card.classList.add('vh-folded');
  }

  async function scan(active) {
    const cards = new Set(findCards());
    for (const [card, entry] of entries) {
      if (!cards.has(card) || (entry.panel && !entry.panel.isConnected)) clear(card);
    }
    const pending = [];
    for (const card of cards) {
      const text = readText(card);
      const old = entries.get(card);
      if (old?.text === text) {
        if (old.panel?.classList.contains('vh-summary') && card.previousSibling !== old.panel) card.before(old.panel);
        continue;
      }
      if (old) clear(card);
      if (!text) continue;
      const entry = {card, text, id: String(++active.sequence)};
      entries.set(card, entry);
      pending.push(entry);
    }
    try {
      for (let offset = 0; offset < pending.length; offset += 50) {
        if (session !== active) return;
        const batch = pending.slice(offset, offset + 50);
        const reply = await call({type: 'screen', config: active.config,
          cards: batch.map(({id, text}) => ({id, text: Array.from(text).slice(0, 12000).join('')}))});
        if (session !== active) return;
        const results = new Map(reply.results.map(result => [result.id, result]));
        for (const entry of batch) {
          if (entries.get(entry.card) !== entry || !entry.card.isConnected) continue;
          if (readText(entry.card) !== entry.text) { clear(entry.card); schedule(); continue; }
          if (!results.has(entry.id)) throw new Error('服务未返回完整的卡片结果');
          render(entry, results.get(entry.id), active.config);
        }
      }
    } catch (error) {
      for (const entry of pending) {
        if (!entry.panel && entries.get(entry.card) === entry) clear(entry.card);
      }
      throw error;
    }
  }

  function schedule() {
    clearTimeout(timer);
    timer = setTimeout(() => {
      if (session) scan(session).catch(error => console.warn('VeriHire 增量扫描失败', error.message));
    }, 400);
  }

  const observer = new MutationObserver(records => {
    if (records.some(record => {
      const parent = record.target.nodeType === Node.TEXT_NODE ? record.target.parentElement : record.target;
      if (parent?.closest('.vh-panel')) return false;
      return record.type === 'characterData' || [...record.addedNodes, ...record.removedNodes].some(node => !node.classList?.contains('vh-panel'));
    })) schedule();
  });

  chrome.runtime.onMessage.addListener(({type, config}, sender, reply) => {
    if (!['scan', 'reset'].includes(type)) return;
    reset();
    if (type === 'reset') { reply({count: 0}); return; }
    const active = {config, sequence: 0};
    session = active;
    observer.observe(document.body, {childList: true, subtree: true, characterData: true});
    scan(active).then(() => reply({count: entries.size}), error => {
      if (session === active) reset();
      reply({error: `扫描失败：${error.message}`});
    });
    return true;
  });
})();
