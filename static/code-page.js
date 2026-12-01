(() => {
  const messages = {
    ready: ['已收到验证码', '验证码仅用于本次登录'],
    waiting: ['等待新验证码', '账号已连接，最近 10 分钟暂无登录验证码'],
    invalid_link: ['链接已失效', '链接无效、已到期或已轮换，请向管理员获取当前链接'],
    session_unavailable: ['账号会话已失效', '需要重新登录并导入新的 Session'],
    busy: ['正在读取验证码', '已有读取请求，请稍后刷新'],
    temporarily_unavailable: ['暂时读取失败', '读取服务暂时不可用，请稍后重试']
  };
  const title = document.querySelector('#code-status');
  const description = document.querySelector('#code-description');
  const output = document.querySelector('.code-output');
  const value = document.querySelector('#code-value');
  const received = document.querySelector('#code-received');
  const refresh = document.querySelector('#refresh-code');
  const feedback = document.querySelector('#code-feedback');
  let status = document.body.dataset.status;
  let expiresAt = Number(document.body.dataset.codeExpires || 0);
  let pending = false;
  let deadline = Date.now() + 300000;
  let lastFetch = Date.now();
  window.lucide?.createIcons();

  function show(data) {
    status = Object.hasOwn(messages, data.status) ? data.status : 'temporarily_unavailable';
    if (status === 'ready' && (!/^\d{5,6}$/.test(data.code || '') || Number(data.code_expires_at) * 1000 <= Date.now())) status = 'waiting';
    const ready = status === 'ready';
    [title.textContent, description.textContent] = messages[status];
    title.classList.toggle('error-text', ['invalid_link', 'session_unavailable', 'temporarily_unavailable'].includes(status));
    value.textContent = ready ? data.code : '';
    output.hidden = !ready;
    expiresAt = ready ? Number(data.code_expires_at) : 0;
    received.textContent = ready ? data.received_at || '' : '';
    refresh.hidden = ['invalid_link', 'session_unavailable'].includes(status);
    feedback.textContent = '';
  }

  async function fetchCode() {
    if (pending) return;
    pending = true;
    lastFetch = Date.now();
    refresh.disabled = true;
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 40000);
    try {
      const url = new URL(location.href);
      url.searchParams.set('format', 'json');
      const response = await fetch(url, { headers: { Accept: 'application/json' }, cache: 'no-store', signal: controller.signal });
      show(await response.json());
    } catch (_error) {
      show({ status: 'temporarily_unavailable' });
    } finally {
      clearTimeout(timeout);
      pending = false;
      refresh.disabled = false;
    }
  }

  refresh.addEventListener('click', () => { deadline = Date.now() + 300000; fetchCode(); });
  document.querySelector('#copy-code').addEventListener('click', async () => {
    if (status !== 'ready' || expiresAt * 1000 <= Date.now()) return;
    try {
      await navigator.clipboard.writeText(value.textContent);
      feedback.textContent = '已复制';
    } catch (_error) {
      feedback.textContent = '复制失败，请手动选择验证码';
    }
  });
  setInterval(() => {
    if (status === 'ready' && expiresAt * 1000 <= Date.now()) show({ status: 'waiting' });
    if (!document.hidden && Date.now() < deadline && Date.now() - lastFetch >= 15000 && ['ready', 'waiting', 'busy'].includes(status)) fetchCode();
  }, 1000);
})();
