const passwordInput = document.querySelector('#admin-password');
const csrfToken = document.querySelector('#login-csrf').value;
const loginButton = document.querySelector('#login-button');
const message = document.querySelector('#login-message');
window.lucide?.createIcons();

async function login(payload) {
  const response = await fetch('/auth/login', {
    method: 'POST',
    headers: {'Content-Type': 'application/json', 'X-CSRF-Token': csrfToken},
    body: JSON.stringify(payload),
  });
  const body = await response.json();
  if (!response.ok) throw new Error(body.error || '请求失败');
  return body;
}

document.querySelector('#login-form').addEventListener('submit', async (event) => {
  event.preventDefault();
  message.textContent = '';
  loginButton.disabled = true;
  try {
    const result = await login({password: passwordInput.value});
    window.location.assign(result.redirect);
  } catch (error) {
    message.textContent = error.message;
    loginButton.disabled = false;
    passwordInput.select();
  }
});
