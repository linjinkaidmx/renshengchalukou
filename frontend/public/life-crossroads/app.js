(() => {
  'use strict';

  const stage = document.getElementById('stage');
  const badgeTrigger = document.getElementById('badgeTrigger');
  const startBtn = document.getElementById('startBtn');
  const continueBtn = document.getElementById('continueBtn');
  const storyModal = document.getElementById('storyModal');
  const storyList = document.getElementById('storyList');
  const toastEl = document.getElementById('toast');

  let settleTimer = null;
  let toastTimer = null;

  /* ------------------------------------------------------------------------
     1. Floating Entrance Choreography & Replay
     ------------------------------------------------------------------------ */
  function playEntrance() {
    clearTimeout(settleTimer);
    stage.classList.remove('is-ready', 'is-settled');
    // Force reflow so all staggered floating keyframes replay cleanly from 0%
    void stage.offsetWidth;
    requestAnimationFrame(() => {
      stage.classList.add('is-ready');
      // After entrance finishes (~2.45s), lock static transforms so button hover stays snappy
      settleTimer = setTimeout(() => {
        stage.classList.add('is-settled');
      }, 2450);
    });
  }

  // Wait briefly for font/layout paint then fire silky entrance
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', () => {
      requestAnimationFrame(playEntrance);
    });
  } else {
    requestAnimationFrame(playEntrance);
  }

  // Click classical badge or press 'R' to replay floating entrance animation
  badgeTrigger.addEventListener('click', () => {
    playEntrance();
  });
  badgeTrigger.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' || e.key === ' ') {
      e.preventDefault();
      playEntrance();
    }
  });

  /* ------------------------------------------------------------------------
     2. Tactile Button Ripple & Story Engine
     ------------------------------------------------------------------------ */
  function spawnRipple(btn, event) {
    const rect = btn.getBoundingClientRect();
    const size = Math.max(rect.width, rect.height) * 0.55;
    const x = (event.clientX ? event.clientX - rect.left : rect.width / 2) - size / 2;
    const y = (event.clientY ? event.clientY - rect.top : rect.height / 2) - size / 2;

    const ripple = document.createElement('span');
    ripple.className = 'btn-ripple';
    ripple.style.width = `${size}px`;
    ripple.style.height = `${size}px`;
    ripple.style.left = `${x}px`;
    ripple.style.top = `${y}px`;
    btn.appendChild(ripple);
    ripple.addEventListener('animationend', () => ripple.remove(), { once: true });
  }

  function showToast(message) {
    clearTimeout(toastTimer);
    toastEl.textContent = message;
    toastEl.classList.add('is-visible');
    toastTimer = setTimeout(() => {
      toastEl.classList.remove('is-visible');
    }, 2800);
  }

  const coverPage = '/life-crossroads/index.html';
  const localFile = location.protocol === 'file:';
  const gameOrigin = document.currentScript?.dataset.gameOrigin || (localFile ? 'http://127.0.0.1:5173' : location.origin);
  const separateDocument = localFile || location.origin !== gameOrigin;
  const heroContent = document.getElementById('heroContent');
  const dateFormat = new Intl.DateTimeFormat('zh-CN', {
    year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false
  });
  const genreLabels = {
    realistic: '现实·克制', romance: '言情·温情', healing: '治愈·释然', angst: '虐心·纠结',
    uplift: '爽文·逆袭', suspense: '悬疑·推理', horror: '恐怖·惊悚', fantasy: '奇幻·科幻'
  };
  let actionVersion = 0;
  let lastFocus = null;

  function playedAt(run) {
    return Date.parse(run.last_played_at || run.updated_at || run.created_at) || 0;
  }

  async function readArchives() {
    const options = { credentials: 'same-origin', cache: 'no-store', signal: AbortSignal.timeout(15000) };
    // The first request establishes the same guest cookie used by the React reader.
    const identity = await fetch('/api/v2/auth/me', options);
    if (!identity.ok) throw new Error('Account unavailable');
    const response = await fetch('/api/v2/stories', options);
    if (!response.ok) throw new Error('Archive unavailable');
    const { runs } = await response.json();
    if (!Array.isArray(runs)) throw new Error('Invalid archive');
    return runs.slice().sort((a, b) => playedAt(b) - playedAt(a));
  }

  function storyUrl(run) {
    const page = run.status === 'completed' ? 'ending' : 'story';
    return `/v2/${page}/${encodeURIComponent(run.run_id)}`;
  }

  function markPlayed(run) {
    void fetch(`/api/v2/stories/${encodeURIComponent(run.run_id)}/played`, {
      method: 'POST', credentials: 'same-origin', keepalive: true
    }).catch(() => {});
  }

  function textElement(tag, className, text) {
    const el = document.createElement(tag);
    el.className = className;
    el.textContent = text;
    return el;
  }

  function archiveItem(run) {
    const root = run.tree?.nodes?.[run.tree.root_id];
    const current = run.tree?.nodes?.[run.tree.current_node_id];
    const genre = root?.genre || current?.genre || run.intent?.genre;
    const genreId = Object.keys(genreLabels).find(key => key === genre || genreLabels[key] === run.story_type);
    const label = run.story_type || genreLabels[genreId] || genre || '题材待定';
    const stage = run.current_stage ?? current?.depth;
    const total = run.total_stages ?? run.budget?.target_nodes;
    const completed = run.status === 'completed';
    let progress = '进度待确认';
    if (completed) progress = '已抵达结局 · 100%';
    else if (Number.isFinite(stage) && stage >= 0 && total > 0) {
      progress = `${Math.min(stage, total)}/${total} 次抉择 · ${Math.min(99, Math.round(100 * stage / total))}%`;
    }
    const row = document.createElement('a');
    row.className = 'story-item archive-run';
    row.href = storyUrl(run);
    const img = document.createElement('img');
    const fallback = genreId ? `./covers/${genreId}.webp` : './assets/bg-desktop.jpg';
    img.className = 'archive-cover';
    img.alt = '';
    const scene = root?.visual?.background?.url || current?.visual?.background?.url;
    img.src = scene && scene !== `/bg-fallback/${genreId}.png` ? scene : fallback;
    img.addEventListener('error', () => { img.src = fallback; }, { once: true });
    const played = playedAt(run);
    const time = played ? dateFormat.format(played) : '时间未记录';
    row.append(img, textElement('span', 'story-item__name', run.title || `${label} · 待生成`),
      textElement('span', 'story-item__meta', `${label} · ${progress}`),
      textElement('span', 'story-item__meta', `${run.last_played_at ? '最后游玩' : '最后更新'}　${time}`),
      textElement('span', 'story-item__meta archive-action', completed ? '查看结局 →' : '继续故事 →'));
    row.addEventListener('click', () => markPlayed(run));
    return row;
  }

  async function loadArchiveList() {
    const version = ++actionVersion;
    storyList.setAttribute('aria-busy', 'true');
    storyList.replaceChildren(textElement('p', 'archive-message', '正在打开人生档案…'));
    try {
      const runs = await readArchives();
      if (version !== actionVersion) return;
      storyList.replaceChildren(...(runs.length
        ? runs.slice(0, 2).map(archiveItem)
        : [textElement('p', 'archive-message', '还没有故事档案。开启新故事后，可以在这里接着玩。')]));
    } catch {
      if (version !== actionVersion) return;
      const retry = textElement('button', 'archive-retry', '重新加载');
      retry.type = 'button';
      retry.addEventListener('click', loadArchiveList);
      storyList.replaceChildren(textElement('p', 'archive-message', '暂时无法读取存档。'), retry);
    } finally {
      if (version === actionVersion) storyList.setAttribute('aria-busy', 'false');
    }
  }

  function openModal() {
    if (separateDocument) { location.assign(gameOrigin + coverPage + '#story-archives'); return; }
    if (storyModal.classList.contains('is-open')) return;
    lastFocus = document.activeElement;
    heroContent.inert = true;
    storyModal.classList.add('is-open');
    storyModal.setAttribute('aria-hidden', 'false');
    storyModal.querySelector('.story-modal__close').focus();
    void loadArchiveList();
  }

  function closeModal() {
    ++actionVersion;
    heroContent.inert = false;
    (lastFocus && lastFocus !== document.body ? lastFocus : startBtn).focus();
    storyModal.classList.remove('is-open');
    storyModal.setAttribute('aria-hidden', 'true');
    if (location.hash === '#story-archives') history.replaceState(null, '', location.pathname + location.search);
  }

  startBtn.addEventListener('click', (e) => {
    ++actionVersion;
    spawnRipple(startBtn, e);
    setTimeout(openModal, 140);
  });

  async function resumeLatest() {
    if (separateDocument) { location.assign(gameOrigin + coverPage + '#resume'); return; }
    if (continueBtn.getAttribute('aria-busy') === 'true') return;
    const version = ++actionVersion;
    continueBtn.setAttribute('aria-busy', 'true');
    try {
      const [run] = await readArchives();
      if (version !== actionVersion) return;
      if (run) { markPlayed(run); location.assign(storyUrl(run)); }
      else showToast('尚无上次旅程记录，请先点击「开始体验」启程');
    } catch {
      if (version === actionVersion) showToast('暂时无法读取存档，请稍后重试。');
    } finally {
      continueBtn.removeAttribute('aria-busy');
    }
  }
  continueBtn.addEventListener('click', resumeLatest);

  storyModal.addEventListener('click', (e) => {
    if (e.target.closest('[data-close-modal]')) {
      closeModal();
    }
  });

  window.addEventListener('pageshow', (event) => {
    if (event.persisted && storyModal.classList.contains('is-open')) void loadArchiveList();
  });

  if (location.hash === '#story-archives') openModal();
  if (location.hash === '#resume') {
    history.replaceState(null, '', location.pathname + location.search);
    void resumeLatest();
  }

  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && storyModal.classList.contains('is-open')) {
      closeModal();
    } else if (
      (e.key === 'r' || e.key === 'R') &&
      !storyModal.classList.contains('is-open') &&
      !e.metaKey &&
      !e.ctrlKey &&
      !e.altKey
    ) {
      playEntrance();
    }
  });

  /* ------------------------------------------------------------------------
     3. Subtle Sunlit Xuan-Paper Dust Motes Canvas (Atmospheric Polish)
     ------------------------------------------------------------------------ */
  const canvas = document.getElementById('ambientCanvas');
  const ctx = canvas.getContext('2d');
  const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

  if (ctx && !reducedMotion) {
    let width = 0;
    let height = 0;
    let dpr = 1;
    const motes = [];
    const MOTE_COUNT = 22;

    function resize() {
      dpr = Math.min(window.devicePixelRatio || 1, 2);
      width = window.innerWidth;
      height = window.innerHeight;
      canvas.width = Math.round(width * dpr);
      canvas.height = Math.round(height * dpr);
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    }

    function createMote(randomY = true) {
      return {
        x: Math.random() * width,
        y: randomY ? Math.random() * height : height + 10,
        r: 0.9 + Math.random() * 1.9,
        vx: 0.08 + Math.random() * 0.22,
        vy: -(0.06 + Math.random() * 0.18),
        phase: Math.random() * Math.PI * 2,
        alpha: 0.12 + Math.random() * 0.24,
        warm: Math.random() > 0.35,
      };
    }

    resize();
    for (let i = 0; i < MOTE_COUNT; i++) {
      motes.push(createMote(true));
    }

    window.addEventListener('resize', resize, { passive: true });

    let t = 0;
    function tick() {
      t += 0.012;
      ctx.clearRect(0, 0, width, height);

      for (const m of motes) {
        m.x += m.vx + Math.sin(t + m.phase) * 0.12;
        m.y += m.vy;

        if (m.y < -12 || m.x > width + 12) {
          m.x = Math.random() * width * 0.85;
          m.y = height + 8;
        }

        const pulse = 0.65 + 0.35 * Math.sin(t * 1.3 + m.phase);
        const a = m.alpha * pulse;
        const grad = ctx.createRadialGradient(m.x, m.y, 0, m.x, m.y, m.r * 2.4);
        if (m.warm) {
          grad.addColorStop(0, `rgba(255, 244, 218, ${a})`);
          grad.addColorStop(1, 'rgba(255, 244, 218, 0)');
        } else {
          grad.addColorStop(0, `rgba(218, 238, 232, ${a * 0.85})`);
          grad.addColorStop(1, 'rgba(218, 238, 232, 0)');
        }

        ctx.fillStyle = grad;
        ctx.beginPath();
        ctx.arc(m.x, m.y, m.r * 2.4, 0, Math.PI * 2);
        ctx.fill();
      }

      requestAnimationFrame(tick);
    }

    requestAnimationFrame(tick);
  }
})();
