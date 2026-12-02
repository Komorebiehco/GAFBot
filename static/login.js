const passwordInput = document.querySelector('#admin-password');
const csrfToken = document.querySelector('#login-csrf').value;
const loginButton = document.querySelector('#login-button');
const message = document.querySelector('#login-message');
const passwordToggle = document.querySelector('#toggle-password');
const loginStatus = document.querySelector('#login-status');
const loginText = document.querySelector('#login-button-text');
window.lucide?.createIcons();

function setLoginPhase(phase, text) {
  loginStatus.dataset.phase = phase;
  loginStatus.querySelector('.sync-text').textContent = text;
}

passwordToggle.addEventListener('click', () => {
  const visible = passwordInput.type === 'password';
  passwordInput.type = visible ? 'text' : 'password';
  passwordToggle.setAttribute('aria-pressed', String(visible));
  passwordToggle.title = visible ? '隐藏密码' : '显示密码';
  passwordToggle.setAttribute('aria-label', passwordToggle.title);
});
for (const name of ['keydown', 'keyup']) passwordInput.addEventListener(name, event => {
  document.querySelector('#login-caps').hidden = !event.getModifierState('CapsLock');
});
passwordInput.addEventListener('input', () => {
  passwordInput.removeAttribute('aria-invalid');
  if (!loginButton.disabled) {message.textContent = ''; setLoginPhase('idle', '待验证');}
});

async function login(payload) {
  const response = await fetch('/auth/login', {
    method: 'POST',
    headers: {'Content-Type': 'application/json', 'X-CSRF-Token': csrfToken},
    body: JSON.stringify(payload),
  });
  const body = await response.json().catch(() => ({error: '服务暂时不可用，请稍后重试'}));
  if (!response.ok) throw new Error(body.error || '请求失败');
  if (body.ok !== true) throw new Error(body.error || '登录响应无效，请重试');
  return body;
}

document.querySelector('#login-form').addEventListener('submit', async (event) => {
  event.preventDefault();
  if (loginButton.disabled) return;
  message.textContent = '';
  loginButton.disabled = true;
  loginText.textContent = '正在验证';
  document.querySelector('#login-form').setAttribute('aria-busy', 'true');
  setLoginPhase('loading', '验证中');
  try {
    const result = await login({password: passwordInput.value});
    setLoginPhase('ready', '已验证');
    loginText.textContent = '正在进入';
    window.location.assign(result.redirect || '/');
  } catch (error) {
    message.textContent = error instanceof TypeError ? '网络连接失败，请重试' : error.message;
    setLoginPhase('error', '验证失败');
    loginText.textContent = '重新登录';
    loginButton.disabled = false;
    document.querySelector('#login-form').setAttribute('aria-busy', 'false');
    passwordInput.setAttribute('aria-invalid', 'true');
    passwordInput.select();
  }
});
