const state = {view: 'overview', accounts: [], users: [], audit: [], proxies: {items: [], summary: {}}, proxyTestResult: null, proxyTesting: false, stats: {}, capabilities: {}, status: 'all', query: '', proxyQuery: '', proxyPage: 1, selected: new Set(), toolSelected: new Set(), fileSelected: new Set(), batchRunning: false, toolRunning: false, phoneLoginJobId: null, phoneLoginJob: null, phoneLoginStatus: '', phoneLoginBusy: false, phoneBatchBusy: false};
const csrf = document.body.dataset.csrf;
state.accountGroups = {revision: '0', groups: [], assignments: {}};
state.groupFilter = 'all';
state.groupsReady = false;
let groupBusy = false;
let groupAssignment = null;
const groupDialog = document.querySelector('#account-groups-dialog');
const assignGroupDialog = document.querySelector('#assign-account-group-dialog');
const groupFilter = document.querySelector('#account-group-filter');
const tbody = document.querySelector('#table-body');
const thead = document.querySelector('#table-head');
const empty = document.querySelector('#empty-state');
const toast = document.querySelector('#toast');
const batchAction = document.querySelector('#batch-action');
const batchButton = document.querySelector('#run-batch');
const selectedCount = document.querySelector('#selected-count');
const checkAllButton = document.querySelector('#check-all');
const importButton = document.querySelector('#import-accounts');
const importDialog = document.querySelector('#import-dialog');
const importForm = document.querySelector('#import-form');
const importSource = document.querySelector('#import-source');
const importArchive = document.querySelector('#import-archive');
const importPhoneEntries = document.querySelector('#import-phone-entries');
const importPhoneFile = document.querySelector('#import-phone-file');
const overviewView = document.querySelector('#overview-view');
const toolsView = document.querySelector('#tools-view');
const workspaceView = document.querySelector('#workspace-view');
const tableWrap = document.querySelector('#table-wrap');
const proxySummary = document.querySelector('#proxy-summary');
const proxyMetrics = document.querySelector('#proxy-metrics');
const proxyTableBody = document.querySelector('#proxy-table-body');
const proxyImportForm = document.querySelector('#proxy-import-form');
const proxyInput = document.querySelector('#proxy-input');
const proxyFile = document.querySelector('#proxy-file');
const proxyImportButton = document.querySelector('#proxy-import-button');
const proxySampleSize = document.querySelector('#proxy-sample-size');
const proxySampleButton = document.querySelector('#proxy-sample-test');
const proxyClearButton = document.querySelector('#proxy-clear-all');
let proxyClearing = false;
let cleanupBusy = false;
let joinBusy = false;
const proxyTestResult = document.querySelector('#proxy-test-result');
const proxySearch = document.querySelector('#proxy-search');
const proxyPageInfo = document.querySelector('#proxy-page-info');
const auditLog = document.querySelector('#audit-log');
const capabilitiesSummary = document.querySelector('#capabilities-summary');
let capabilityGroup = 'all';
let capabilityBusy = false;
let capabilitiesReady = false;
const controlGroups = [['all', '全部功能', 'blocks'], ['automation', '自动任务', 'timer'], ['accounts', '账号管理', 'contact-round'], ['security', '安全与隐私', 'shield-check'], ['files', '文件工具', 'files'], ['admin', 'Bot 管理', 'users']];
const configureAutomation = document.querySelector('#configure-automation');
const automationDialog = document.querySelector('#automation-dialog');
const automationForm = document.querySelector('#automation-form');
const autoKickDevices = document.querySelector('#auto-kick-devices');
const autoKickRetry = document.querySelector('#auto-kick-retry');
const autoProxyCheck = document.querySelector('#auto-proxy-check');
const autoApiRotation = document.querySelector('#auto-api-rotation');
const periodicKickHours = document.querySelector('#periodic-kick-hours');
const retryHours = document.querySelector('#retry-hours');
const scanMinutes = document.querySelector('#scan-minutes');
const proxyCheckIntervalMinutes = document.querySelector('#proxy-check-interval-minutes');
const proxyCheckSampleSize = document.querySelector('#proxy-check-sample-size');
const saveAutomation = document.querySelector('#save-automation');
const phoneLoginForm = document.querySelector('#phone-login-form');
const phoneLoginState = document.querySelector('#phone-login-state');
const phoneLoginPhone = document.querySelector('#phone-login-phone');
const phoneLoginCodeApi = document.querySelector('#phone-login-code-api');
const phoneLoginProbe = document.querySelector('#phone-login-probe');
const phoneLoginCodeField = document.querySelector('#phone-login-code-field');
const phoneLoginCode = document.querySelector('#phone-login-code');
const phoneLoginTwoFaField = document.querySelector('#phone-login-two-fa-field');
const phoneLoginTwoFa = document.querySelector('#phone-login-two-fa');
const phoneLoginStart = document.querySelector('#phone-login-start');
const phoneLoginSubmitCode = document.querySelector('#phone-login-submit-code');
const phoneLoginFetchCode = document.querySelector('#phone-login-fetch-code');
const phoneLoginSubmitTwoFa = document.querySelector('#phone-login-submit-two-fa');
const phoneLoginResult = document.querySelector('#phone-login-result');
const phoneBatchForm = document.querySelector('#phone-batch-form');
const phoneBatchEntries = document.querySelector('#phone-batch-entries');
const phoneBatchFile = document.querySelector('#phone-batch-file');
const phoneBatchSubmit = document.querySelector('#phone-batch-submit');

const escapeHtml = value => String(value ?? '').replace(/[&<>'"]/g, char => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', "'": '&#39;', '"': '&quot;'}[char]));
const dateText = value => value ? new Intl.DateTimeFormat('zh-CN', {dateStyle: 'medium', timeStyle: 'short'}).format(new Date(value)) : '尚未执行';

const DIAL_CODES = {
  '1': '美国/加拿大 🇺🇸', '7': '俄罗斯/哈萨克斯坦 🇷🇺', '20': '埃及 🇪🇬', '27': '南非 🇿🇦',
  '30': '希腊 🇬🇷', '31': '荷兰 🇳🇱', '32': '比利时 🇧🇪', '33': '法国 🇫🇷', '34': '西班牙 🇪🇸',
  '36': '匈牙利 🇭🇺', '39': '意大利 🇮🇹', '40': '罗马尼亚 🇷🇴', '41': '瑞士 🇨🇭', '43': '奥地利 🇦🇹',
  '44': '英国 🇬🇧', '45': '丹麦 🇩🇰', '46': '瑞典 🇸🇪', '47': '挪威 🇳🇴', '48': '波兰 🇵🇱', '49': '德国 🇩🇪',
  '51': '秘鲁 🇵🇪', '52': '墨西哥 🇲🇽', '53': '古巴 🇨🇺', '54': '阿根廷 🇦🇷', '55': '巴西 🇧🇷',
  '56': '智利 🇨🇱', '57': '哥伦比亚 🇨🇴', '58': '委内瑞拉 🇻🇪', '60': '马来西亚 🇲🇾',
  '61': '澳大利亚 🇦🇺', '62': '印度尼西亚 🇮🇩', '63': '菲律宾 🇵🇭', '64': '新西兰 🇳🇿',
  '65': '新加坡 🇸🇬', '66': '泰国 🇹🇭', '81': '日本 🇯🇵', '82': '韩国 🇰🇷', '84': '越南 🇻🇳',
  '86': '中国 🇨🇳', '90': '土耳其 🇹🇷', '91': '印度 🇮🇳', '92': '巴基斯坦 🇵🇰', '93': '阿富汗 🇦🇫',
  '94': '斯里兰卡 🇱🇰', '95': '缅甸 🇲🇲', '98': '伊朗 🇮🇷', '212': '摩洛哥 🇲🇦',
  '213': '阿尔及利亚 🇩🇿', '216': '突尼斯 🇹🇳', '218': '利比亚 🇱🇾', '220': '冈比亚 🇬🇲',
  '221': '塞内加尔 🇸🇳', '233': '加纳 🇬🇭', '234': '尼日利亚 🇳🇬', '237': '喀麦隆 🇨🇲',
  '249': '苏丹 🇸🇩', '251': '埃塞俄比亚 🇪🇹', '254': '肯尼亚 🇰🇪', '255': '坦桑尼亚 🇹🇿',
  '256': '乌干达 🇺🇬', '260': '赞比亚 🇿🇲', '263': '津巴布韦 🇿🇼', '351': '葡萄牙 🇵🇹',
  '352': '卢森堡 🇱🇺', '353': '爱尔兰 🇮🇪', '354': '冰岛 🇮🇸', '355': '阿尔巴尼亚 🇦🇱',
  '358': '芬兰 🇫🇮', '359': '保加利亚 🇧🇬', '370': '立陶宛 🇱🇹', '371': '拉脱维亚 🇱🇻',
  '372': '爱沙尼亚 🇪🇪', '373': '摩尔多瓦 🇲🇩', '374': '亚美尼亚 🇦🇲', '375': '白俄罗斯 🇧🇾',
  '380': '乌克兰 🇺🇦', '381': '塞尔维亚 🇷🇸', '385': '克罗地亚 🇭🇷', '386': '斯洛文尼亚 🇸🇮',
  '420': '捷克 🇨🇿', '421': '斯洛伐克 🇸🇰', '593': '厄瓜多尔 🇪🇨', '595': '巴拉圭 🇵🇾',
  '598': '乌拉圭 🇺🇾', '852': '中国香港 🇭🇰', '853': '中国澳门 🇲🇴', '855': '柬埔寨 🇰🇭',
  '856': '老挝 🇱🇦', '880': '孟加拉国 🇧🇩', '886': '中国台湾 🇹🇼', '960': '马尔代夫 🇲🇻',
  '961': '黎巴嫩 🇱🇧', '962': '约旦 🇯🇴', '963': '叙利亚 🇸🇾', '964': '伊拉克 🇮🇶',
  '965': '科威特 🇰🇼', '966': '沙特阿拉伯 🇸🇦', '967': '也门 🇾🇪', '968': '阿曼 🇴🇲',
  '971': '阿联酋 🇦🇪', '972': '以色列 🇮🇱', '973': '巴林 🇧🇭', '974': '卡塔尔 🇶🇦',
  '975': '不丹 🇧🇹', '976': '蒙古 🇲🇳', '977': '尼泊尔 🇳🇵', '992': '塔吉克斯坦 🇹🇯',
  '993': '土库曼斯坦 🇹🇲', '994': '阿塞拜疆 🇦🇿', '995': '格鲁吉亚 🇬🇪',
  '996': '吉尔吉斯斯坦 🇰🇬', '998': '乌兹别克斯坦 🇺🇿'
};

function dialOf(phone) {
  const digits = String(phone || '').replace(/\D/g, '');
  for (const length of [3, 2, 1]) {
    const code = digits.slice(0, length);
    if (DIAL_CODES[code]) return {code, country: DIAL_CODES[code]};
  }
  return null;
}

function countryOf(phone) {
  return dialOf(phone)?.country || '未识别';
}

function accountPhone(phone) {
  const original = String(phone || '').trim();
  if (!/^\+?[\d\s()-]+$/.test(original)) return escapeHtml(original);
  const digits = original.replace(/\D/g, '');
  const dial = dialOf(digits);
  if (!dial || digits.length <= dial.code.length) return escapeHtml(original);
  return `<span class="phone-number"><span class="phone-dial">+${dial.code}</span> <span class="phone-national">${digits.slice(dial.code.length)}</span></span>`;
}

function refreshIcons() {
  if (window.lucide) window.lucide.createIcons();
}

function notify(message, error = false) {
  toast.textContent = message;
  toast.className = `toast show${error ? ' error' : ''}`;
  setTimeout(() => toast.className = 'toast', 3200);
}

async function api(url, options = {}) {
  const response = await fetch(url, {headers: {'Content-Type': 'application/json', 'X-CSRF-Token': csrf, ...(options.headers || {})}, ...options});
  const raw = await response.text();
  let body;
  try {
    body = raw ? JSON.parse(raw) : {};
  } catch (_error) {
    throw new Error(`服务返回了非 JSON 响应（HTTP ${response.status}）`);
  }
  if (!response.ok) throw new Error(body.error || '请求失败');
  return body;
}

async function uploadApi(url, body) {
  const response = await fetch(url, {method: 'POST', headers: {'X-CSRF-Token': csrf}, body});
  const raw = await response.text();
  let result;
  try {
    result = raw ? JSON.parse(raw) : {};
  } catch (_error) {
    throw new Error(`服务返回了非 JSON 响应（HTTP ${response.status}）`);
  }
  if (!response.ok) throw new Error(result.error || '上传失败');
  return result;
}

function statusBadge(status, message) {
  const labels = {alive: '正常', frozen: '冻结', dead: '失效', warning: '需关注', unknown: '待检查'};
  const detail = escapeHtml(message || '');
  return `<div class="security-status"><span class="status ${escapeHtml(status)}"><i></i>${labels[status] || escapeHtml(status)}</span><small title="${detail}">${detail}</small></div>`;
}

function operationResult(item, key, label) {
  const result = item.operations?.[key];
  const status = result?.status || 'idle';
  const labels = {idle: '未执行', pending: '处理中', success: '已完成', failed: '失败'};
  const message = result?.message || '尚无操作记录';
  const timestamp = result?.completed_at || result?.updated_at;
  return `<div class="operation-result ${status}" title="${escapeHtml(message)}">
    <span>${escapeHtml(label)}</span>
    <strong>${labels[status] || escapeHtml(status)}</strong>
    <small>${timestamp ? dateText(timestamp) : '—'}</small>
  </div>`;
}

function okpayResult(item) {
  const result = item.operations?.okpay_balance;
  const status = result?.status || 'idle';
  const balances = result?.detail?.balances || {};
  const order = ['USDT', 'TRX', 'CNY', 'balance'];
  const labels = {balance: '余额'};
  const values = order.filter(key => balances[key] !== undefined).map(key =>
    `<span><strong>${escapeHtml(balances[key])}</strong><small>${escapeHtml(labels[key] || key)}</small></span>`
  );
  const content = values.length ? values.join('') : `<em>${escapeHtml(result?.message || '尚未查询')}</em>`;
  const timestamp = result?.completed_at || result?.updated_at;
  return `<div class="okpay-result ${escapeHtml(status)}" title="${escapeHtml(result?.message || '')}">
    <div>${content}</div><small>${timestamp ? dateText(timestamp) : '—'}</small>
  </div>`;
}

function actionButton(action, id, label, icon, className = '') {
  return `<button class="${className}" data-action="${action}" data-id="${escapeHtml(id)}" title="${escapeHtml(label)}"><i data-lucide="${icon}"></i><span>${escapeHtml(label)}</span></button>`;
}

function accountRows() {
  const query = state.query.toLowerCase();
  return state.accounts.filter(item => {
    const operationText = Object.values(item.operations || {}).map(value => `${value.status || ''} ${value.message || ''}`).join(' ');
    const matchesQuery = !query || [item.id, item.phone, item.display_phone, item.note, accountGroupName(item.id), item.premium === true ? 'premium 会员' : '', countryOf(item.phone || item.display_phone), item.status, item.proxy_label, item.status_message, operationText].some(value => String(value || '').toLowerCase().includes(query));
    const matchesStatus = state.status === 'all' || (state.status === 'alive' ? item.status === 'alive' : item.status !== 'alive');
    const matchesGroup = state.groupFilter === 'all' || accountGroupId(item.id) === state.groupFilter;
    return matchesQuery && matchesStatus && matchesGroup;
  });
}

function accountGroupId(id) {
  const assigned = state.accountGroups.assignments[String(id)] || '';
  return state.accountGroups.groups.some(group => group.id === assigned) ? assigned : '';
}

function accountGroupName(id) {
  if (!state.groupsReady) return '分组暂不可用';
  return state.accountGroups.groups.find(group => group.id === accountGroupId(id))?.name || '未分组';
}

function groupOptions(selected = '') {
  return [{id: '', name: '未分组'}, ...state.accountGroups.groups].map(group =>
    `<option value="${escapeHtml(group.id)}" ${group.id === selected ? 'selected' : ''}>${escapeHtml(group.name)}</option>`
  ).join('');
}

function renderGroupControls() {
  const focused = groupFilter.contains(document.activeElement) ? document.activeElement.dataset.groupFilter : null;
  const counts = new Map([['', 0], ...state.accountGroups.groups.map(group => [group.id, 0])]);
  state.accounts.forEach(item => {const id = accountGroupId(item.id); counts.set(id, counts.get(id) + 1);});
  if (state.groupFilter !== 'all' && !counts.has(state.groupFilter)) state.groupFilter = 'all';
  groupFilter.innerHTML = [{id: 'all', name: '全部账号'}, {id: '', name: '未分组'}, ...state.accountGroups.groups].map(group => {
    const active = group.id === state.groupFilter;
    const count = group.id === 'all' ? state.accounts.length : state.groupsReady ? counts.get(group.id) : '—';
    return `<button type="button" class="group-filter${active ? ' active' : ''}" data-group-filter="${escapeHtml(group.id)}" aria-pressed="${active}" ${!state.groupsReady || groupBusy ? 'disabled' : ''}><span>${escapeHtml(group.name)}</span><strong>${count}</strong></button>`;
  }).join('');
  if (focused !== null) Array.from(groupFilter.children).find(button => button.dataset.groupFilter === focused)?.focus({preventScroll: true});
  document.querySelector('#manage-account-groups').disabled = !state.groupsReady || groupBusy;
  document.querySelector('#account-group-count').textContent = `当前 ${accountRows().length} / 总计 ${state.accounts.length}`;
}

function renderGroupManager() {
  document.querySelector('#account-groups-list').innerHTML = state.accountGroups.groups.length ? state.accountGroups.groups.map(group => {
    const count = state.accounts.filter(item => accountGroupId(item.id) === group.id).length;
    return `<div class="group-editor" data-group-id="${escapeHtml(group.id)}">
      <label class="sr-only" for="group-name-${escapeHtml(group.id)}">分组名称</label>
      <input id="group-name-${escapeHtml(group.id)}" value="${escapeHtml(group.name)}" maxlength="40" aria-label="分组名称 ${escapeHtml(group.name)}">
      <span class="group-member-count">${count} 个账号</span>
      <button class="btn ghost icon-button" data-group-action="rename" type="button" title="保存名称" aria-label="保存名称"><i data-lucide="check"></i></button>
      <button class="btn danger icon-button" data-group-action="delete" type="button" title="删除分组" aria-label="删除分组"><i data-lucide="trash-2"></i></button>
    </div>`;
  }).join('') : '<div class="empty-state">暂无分组</div>';
  refreshIcons();
}

function setGroupBusy(busy) {
  groupBusy = busy;
  document.querySelectorAll('#account-groups-dialog input, #account-groups-dialog button, #assign-account-group-dialog button, #assign-account-group-dialog select, .account-group-button').forEach(element => {element.disabled = busy;});
  renderGroupControls();
  updateBatchControls();
}

async function saveGroupChange(action, payload, revision = state.accountGroups.revision) {
  if (groupBusy || !state.groupsReady) return false;
  setGroupBusy(true);
  try {
    const result = await api(`/api/account-groups/${action}`, {method: 'POST', body: JSON.stringify({...payload, revision})});
    state.accountGroups = result;
    if (action === 'assign') state.selected.clear();
    if (state.view === 'accounts') renderAccounts();
    if (groupDialog.open) renderGroupManager();
    notify(action === 'assign' ? '账号分组已保存' : '分组已保存');
    return true;
  } catch (error) {
    notify(error.message, true);
    return false;
  } finally {
    setGroupBusy(false);
  }
}

async function openGroupAssignment(ids) {
  if (groupBusy || !state.groupsReady || !ids.length) return;
  if (ids.length > 500) {notify('每次最多移动 500 个账号', true); return;}
  groupAssignment = {ids: [...ids], revision: state.accountGroups.revision};
  const current = new Set(ids.map(accountGroupId));
  document.querySelector('#assign-account-group').innerHTML = groupOptions(current.size === 1 ? [...current][0] : '');
  const item = state.accounts.find(account => String(account.id) === ids[0]);
  document.querySelector('#assign-account-group-summary').textContent = ids.length === 1 ? (item?.phone || item?.display_phone || ids[0]) : `已选择 ${ids.length} 个账号`;
  assignGroupDialog.showModal();
}

function updateBatchControls(rows = accountRows()) {
  const accountIds = new Set(state.accounts.map(item => String(item.id)));
  state.selected = new Set([...state.selected].filter(id => accountIds.has(id)));
  const visibleIds = rows.map(item => String(item.id));
  const selectedVisible = visibleIds.filter(id => state.selected.has(id));
  const selectAll = document.querySelector('#select-all');
  if (selectAll) {
    selectAll.checked = visibleIds.length > 0 && selectedVisible.length === visibleIds.length;
    selectAll.indeterminate = selectedVisible.length > 0 && selectedVisible.length < visibleIds.length;
    selectAll.disabled = state.batchRunning || visibleIds.length === 0;
  }
  selectedCount.textContent = state.batchRunning ? selectedCount.textContent : `已选 ${state.selected.size}`;
  batchAction.disabled = state.batchRunning || cleanupBusy || joinBusy || groupBusy;
  batchButton.disabled = state.batchRunning || cleanupBusy || joinBusy || groupBusy || state.selected.size === 0 || !batchAction.value || (batchAction.value === 'set-group' && !state.groupsReady);
  checkAllButton.disabled = state.batchRunning || state.accounts.length === 0;
  document.querySelectorAll('[data-action="clean-account"]').forEach(button => { button.disabled = cleanupBusy; });
}

function renderAccounts() {
  renderGroupControls();
  thead.innerHTML = '<tr><th class="selection-col"><input id="select-all" class="account-checkbox" type="checkbox" aria-label="选择当前列表全部账号"></th><th>账号</th><th>国家/地区</th><th>安全状态</th><th>四项完成情况</th><th>OKPay 余额</th><th>代理</th><th>最近检查</th><th>API 到期</th><th class="actions-col">操作</th></tr>';
  const rows = accountRows();
  tbody.innerHTML = rows.map(item => `<tr>
    <td class="selection-cell"><input class="account-checkbox account-select" type="checkbox" data-id="${escapeHtml(item.id)}" aria-label="选择账号 ${escapeHtml(item.phone || item.display_phone)}" ${state.selected.has(String(item.id)) ? 'checked' : ''}></td>
    <td class="account-cell"><div class="account-main"><strong class="account-phone">${accountPhone(item.phone || item.display_phone)}${item.premium === true ? ' <span class="premium-badge">会员</span>' : ''}</strong><span class="account-note" title="${escapeHtml(item.note || '未备注')}">${escapeHtml(item.note || '未备注')}</span></div><small class="mono">${escapeHtml(item.id)}</small><button class="account-group-button" data-action="set-group" data-id="${escapeHtml(item.id)}" title="设置分组" ${groupBusy || !state.groupsReady ? 'disabled' : ''}><i data-lucide="folder"></i><span>${escapeHtml(accountGroupName(item.id))}</span><i data-lucide="chevron-down"></i></button></td>
    <td class="country-cell"><strong>${escapeHtml(countryOf(item.phone || item.display_phone))}</strong><small>${dialOf(item.phone || item.display_phone) ? '+' + escapeHtml(dialOf(item.phone || item.display_phone).code) : '—'}</small></td>
    <td>${statusBadge(item.status, item.status_message)}</td>
    <td><div class="operation-grid">
      ${operationResult(item, 'two_fa', '2FA')}
      ${operationResult(item, 'kick_devices', '踢设备')}
      ${operationResult(item, 'prevent_recovery', '防找回')}
      ${operationResult(item, 'convert_api', '转 API')}
    </div></td>
    <td>${okpayResult(item)}</td>
    <td><span>${escapeHtml(item.proxy_label)}</span></td>
    <td>${dateText(item.last_checked_at)}</td>
    <td>${dateText(item.api_expires_at)}</td>
    <td class="row-actions">
      ${actionButton('two-fa', item.id, '修改 2FA', 'key-round', 'operation-action')}
      ${actionButton('kick', item.id, '踢设备', 'log-out', 'operation-action')}
      ${actionButton('periodic-kick', item.id, item.periodic_kick?.enabled ? '周期踢：开' : '周期踢：关', 'timer-reset', item.periodic_kick?.enabled ? 'periodic-action enabled' : 'periodic-action')}
      ${actionButton('prevent-recovery', item.id, '防找回', 'shield-check', 'operation-action')}
      ${actionButton('export-material', item.id, '导出 Session/JSON', 'download', 'export-action')}
      ${actionButton('check', item.id, '检查', 'activity')}
      ${actionButton('okpay', item.id, '查 OKPay', 'wallet-cards', 'okpay-action')}
      ${actionButton('open-api', item.id, '打开 API', 'external-link', 'api-link-action')}
      ${actionButton('rotate', item.id, '轮换链接', 'key-round')}
      ${actionButton('note', item.id, item.note ? '编辑备注' : '添加备注', 'notebook-pen', 'note-action')}
      ${actionButton('clean-account', item.id, '清理账号', 'brush', 'cleanup-action')}
      ${actionButton('delete', item.id, '删除', 'trash-2', 'delete')}
    </td>
  </tr>`).join('');
  empty.hidden = rows.length > 0;
  updateBatchControls(rows);
  refreshIcons();
}

function renderStats() {
  document.querySelector('#stat-accounts').textContent = state.accounts.length;
  const definitions = [
    ['two_fa', 'stat-two-fa'],
    ['kick_devices', 'stat-kick'],
    ['prevent_recovery', 'stat-recovery'],
    ['convert_api', 'stat-api']
  ];
  definitions.forEach(([key, element]) => {
    const item = state.stats.operations?.[key] || {};
    document.querySelector(`#${element}`).textContent = item.success_count || 0;
    document.querySelector(`#${element}-detail`).textContent = `失败 ${item.failed_count || 0} / 待 ${item.pending_count || 0}`;
  });
  document.querySelector('#stat-proxy').textContent = state.stats.proxy_pool || 0;
}

function setOverviewPhase(phase) {
  const pill = document.querySelector('#overview-sync');
  pill.dataset.phase = phase;
  pill.querySelector('.sync-text').textContent = {loading: '正在同步', ready: '已同步', error: '同步失败'}[phase];
  document.querySelector('#summary').setAttribute('aria-busy', String(phase === 'loading'));
  document.querySelector('#refresh').disabled = phase === 'loading';
  if (phase === 'ready') {
    const time = new Date().toLocaleTimeString('zh-CN', {hour12: false});
    document.querySelector('#overview-updated').textContent = '更新于 ' + time;
  } else {
    document.querySelector('#overview-updated').textContent = '';
    document.querySelectorAll('#summary .num').forEach(el => el.textContent = '—');
    document.querySelectorAll('#summary .sub2[id]').forEach(el => el.textContent = phase === 'error' ? '未取得数据' : '等待统计');
  }
}

function renderTasks() {
  const definitions = [
    ['two_fa', '修改 2FA'],
    ['kick_devices', '踢其他设备'],
    ['prevent_recovery', '防找回'],
    ['convert_api', '转 API']
  ];
  const body = document.querySelector('#tasks-body');
  body.innerHTML = definitions.map(([key, label]) => {
    const item = state.stats.operations?.[key] || {};
    const pending = Number(item.pending_count) || 0;
    const failed = Number(item.failed_count) || 0;
    const success = Number(item.success_count) || 0;
    const total = success + failed + pending;
    const badgeClass = failed ? 'fail' : pending ? 'pending' : total ? 'ok' : 'pending';
    const badgeText = failed ? '需关注' : pending ? '处理中' : total ? '已完成' : '无记录';
    const progress = total ? Math.round(success * 100 / total) : 0;
    return `<div class="task-row"><div class="task-copy"><strong>${label}</strong><small>完成 ${success} / 失败 ${failed} / 待处理 ${pending}</small></div><meter class="task-meter" aria-label="${label}完成比例" min="0" max="100" value="${progress}">${progress}%</meter><span class="badge ${badgeClass}">${badgeText}</span></div>`;
  }).join('');
}

function renderAutomation() {
  const automation = state.capabilities.automation || {};
  const integrations = state.capabilities.integrations || {};
  const states = [
    ['API 自动轮换', automation.auto_api_rotation ? '已启用' : '未启用', automation.auto_api_rotation ? 'ok' : 'pending', '到期前 10 分钟换新，每次有效期 30 天'],
    ['自动踢设备总开关', automation.auto_kick_devices ? '已启用' : '未启用', automation.auto_kick_devices ? 'ok' : 'pending', `已开启账号 ${automation.periodic_kick_accounts || 0} 个，默认每 ${automation.periodic_kick_hours || 24} 小时执行`],
    ['自动踢设备重试', automation.auto_kick_retry ? '已启用' : '未启用', automation.auto_kick_retry ? 'ok' : 'pending', `失败任务 ${automation.retry_hours || 12} 小时后重试`],
    ['自动检测代理', automation.auto_proxy_check ? '已启用' : '未启用', automation.auto_proxy_check ? 'ok' : 'pending', `每 ${automation.proxy_check_interval_minutes || 30} 分钟抽测 ${automation.proxy_check_sample_size || 50} 条`],
    ['扫描周期', `${Math.round((automation.retry_interval_seconds || 1800) / 60)} 分钟`, 'done', 'Bot 后台定时扫描到期任务'],
    ['待自动重试', `${automation.pending_retry_accounts || 0} 个账号`, automation.pending_retry_accounts ? 'fail' : 'ok', automation.source || 'Supabase 操作记录'],
    ['Supabase 持久化', integrations.supabase ? '已连接' : '未连接', integrations.supabase ? 'ok' : 'fail', '账号、操作、备注和审计'],
    ['管理员密码登录', integrations.password_auth ? '已配置' : '未配置', integrations.password_auth ? 'ok' : 'fail', 'HttpOnly 安全会话'],
    ['OKPay 支付', integrations.okpay ? '已配置' : '未配置', integrations.okpay ? 'ok' : 'pending', '只显示配置状态'],
    ['入群门槛', integrations.join_gate ? '已启用' : '未启用', integrations.join_gate ? 'ok' : 'pending', 'Bot 使用前的频道/群组校验'],
    ['广告位', `${integrations.ads || 0} 个`, integrations.ads ? 'done' : 'pending', '最多 3 个 Bot 菜单广告位']
  ];
  document.querySelector('#automation-body').innerHTML = states.map(([label, value, style, detail]) => `<div class="automation-item"><div><strong>${escapeHtml(label)}</strong><small>${escapeHtml(detail)}</small></div><span class="badge ${style}">${escapeHtml(value)}</span></div>`).join('');
}

function openAutomationSettings() {
  const automation = state.capabilities.automation;
  if (!automation) return notify('自动化设置仍在加载，请稍后重试', true);
  autoKickDevices.checked = automation.auto_kick_devices === true;
  autoKickRetry.checked = automation.auto_kick_retry === true;
  autoProxyCheck.checked = automation.auto_proxy_check === true;
  autoApiRotation.checked = automation.auto_api_rotation === true;
  periodicKickHours.value = automation.periodic_kick_hours || 24;
  retryHours.value = automation.retry_hours || 12;
  scanMinutes.value = Math.max(1, Math.round((automation.retry_interval_seconds || 1800) / 60));
  proxyCheckIntervalMinutes.value = automation.proxy_check_interval_minutes || 30;
  proxyCheckSampleSize.value = automation.proxy_check_sample_size || 50;
  automationDialog.showModal();
  refreshIcons();
}

async function submitAutomationSettings(event) {
  event.preventDefault();
  if (!automationForm.reportValidity()) return;
  const payload = {
    revision: state.capabilities.automation_revision,
    auto_kick_devices: autoKickDevices.checked,
    auto_kick_retry: autoKickRetry.checked,
    auto_proxy_check: autoProxyCheck.checked,
    auto_api_rotation: autoApiRotation.checked,
    periodic_kick_hours: Number(periodicKickHours.value),
    retry_hours: Number(retryHours.value),
    scan_interval_minutes: Number(scanMinutes.value),
    proxy_check_interval_minutes: Number(proxyCheckIntervalMinutes.value),
    proxy_check_sample_size: Number(proxyCheckSampleSize.value)
  };
  saveAutomation.disabled = true;
  saveAutomation.textContent = '保存中...';
  try {
    await api('/api/automation/settings', {method: 'PATCH', body: JSON.stringify(payload)});
    automationDialog.close('confirm');
    notify('自动化设置已保存');
    await load();
  } catch (error) {
    notify(error.message, true);
  } finally {
    saveAutomation.disabled = false;
    saveAutomation.textContent = '保存设置';
  }
}

function renderCapabilities() {
  const features = state.capabilities.features || [];
  const a = state.capabilities.automation || {};
  const enabledCount = features.filter(item => item.enabled).length;
  document.querySelector('#capability-counts').innerHTML = `<span><strong>${enabledCount}</strong>已启用</span><span>${features.length - enabledCount} 已关闭</span><span>${features.length} 项工具</span>`;
  document.querySelector('#capability-filters').innerHTML = controlGroups.map(([key,label,icon]) => `<button type="button" data-control-group="${key}" class="${capabilityGroup === key ? 'active' : ''}" aria-pressed="${capabilityGroup === key}"><i data-lucide="${icon}" aria-hidden="true"></i>${label}</button>`).join('');
  document.querySelector('#capability-refresh').disabled = capabilityBusy;
  const automations = [
    {key:'auto_api_rotation', label:'API 自动轮换', detail:'到期前 10 分钟换新，有效期 30 天', icon:'refresh-cw', dependency:'convert_api'},
    {key:'auto_kick_devices', label:'自动踢设备', detail:`导入后执行；已开启账号按 ${a.periodic_kick_hours || 24} 小时间隔运行`, icon:'monitor-x', dependency:'kick_devices'},
    {key:'auto_kick_retry', label:'踢设备失败重试', detail:`失败后等待 ${a.retry_hours || 12} 小时，每 ${Math.round((a.retry_interval_seconds || 1800) / 60)} 分钟扫描`, icon:'rotate-ccw', dependency:'kick_devices'},
    {key:'auto_proxy_check', label:'代理自动检测与清理', detail:`每 ${a.proxy_check_interval_minutes || 30} 分钟抽测 ${a.proxy_check_sample_size || 50} 条`, icon:'network'}
  ].map(item => ({...item, enabled:a[item.key] === true, group:'automation', surface:'后台任务'}));
  const query = document.querySelector('#capability-search').value.trim().toLocaleLowerCase();
  const all = [...automations, ...features];
  const row = item => {
    const automatic = item.group === 'automation';
    const dependencyOff = automatic && features.some(feature => feature.key === item.dependency && !feature.enabled);
    const status = dependencyOff && item.enabled ? '已暂停' : item.enabled ? '已启用' : '已关闭';
    const detail = dependencyOff ? item.detail + '；关联工具已关闭' : item.detail;
    const surface = automatic ? '后台任务' : item.surface === 'panel' ? '网页' : item.surface === 'bot' ? 'Bot' : '网页 · Bot';
    return `<article class="control-row ${item.enabled ? '' : 'is-disabled'}" data-category="${escapeHtml(item.group)}"><span class="control-icon"><i data-lucide="${escapeHtml(item.icon || 'blocks')}" aria-hidden="true"></i></span><div class="control-copy"><div class="control-name"><strong>${escapeHtml(item.label)}</strong><span class="control-surface">${surface}</span></div><small>${escapeHtml(detail)}</small></div><div class="control-actions"><label class="setting-toggle"><input type="checkbox" role="switch" data-control-kind="${automatic ? 'automation' : 'feature'}" data-control-key="${escapeHtml(item.key)}" aria-label="${escapeHtml(item.label)}" ${item.enabled ? 'checked' : ''} ${capabilityBusy || !capabilitiesReady ? 'disabled' : ''}><span>${status}</span></label><button type="button" class="control-open" data-open-feature="${automatic ? 'automation' : escapeHtml(item.key)}" title="${automatic ? '配置参数' : '打开' + escapeHtml(item.label)}" aria-label="${automatic ? '配置' + escapeHtml(item.label) : '打开' + escapeHtml(item.label)}" ${capabilityBusy || !capabilitiesReady || (!automatic && !item.enabled) ? 'disabled' : ''}><i data-lucide="${automatic ? 'sliders-horizontal' : 'arrow-up-right'}" aria-hidden="true"></i></button></div></article>`;
  };
  document.querySelector('#capability-content').innerHTML = controlGroups.slice(1).map(([key,label,icon]) => {
    if (capabilityGroup !== 'all' && capabilityGroup !== key) return '';
    const items = all.filter(item => item.group === key && (item.label + ' ' + item.detail).toLocaleLowerCase().includes(query));
    return items.length ? `<section class="control-section"><div class="control-section-heading"><i data-lucide="${icon}" aria-hidden="true"></i><h2>${label}</h2><span>${items.filter(item => item.enabled).length} / ${items.length} 已开启</span></div><div class="control-list">${items.map(row).join('')}</div></section>` : '';
  }).join('') || '<div class="empty-state">没有匹配的功能</div>';
  refreshIcons();
}

async function changeCapability(input) {
  if (capabilityBusy || !capabilitiesReady) return;
  const key = input.dataset.controlKey;
  const enabled = input.checked;
  const kind = input.dataset.controlKind;
  const feedback = document.querySelector('#capability-feedback');
  capabilityBusy = true;
  ++viewRequest;
  feedback.classList.remove('error'); feedback.textContent = '正在保存...';
  renderCapabilities();
  try {
    const result = await api(kind === 'feature' ? `/api/features/${encodeURIComponent(key)}` : '/api/automation/settings', {
      method: 'PATCH', body: JSON.stringify(kind === 'feature' ? {enabled, revision:state.capabilities.feature_revision} : {[key]:enabled, revision:state.capabilities.automation_revision})
    });
    if (result.automation) result.automation = {...state.capabilities.automation, ...result.automation};
    Object.assign(state.capabilities, result);
    feedback.textContent = enabled ? '已启用，设置已保存' : '已关闭，设置已保存';
  } catch (error) {
    feedback.classList.add('error'); feedback.textContent = error.message;
    try { state.capabilities = await api('/api/capabilities'); }
    catch { capabilitiesReady = false; feedback.textContent += '；无法确认当前状态，请刷新'; }
  } finally {
    capabilityBusy = false;
    renderCapabilities();
    capabilitiesSummary.querySelector(`[data-control-key="${key}"]`)?.focus();
  }
}

async function navigateToView(view) {
  if (capabilityBusy) return notify('正在保存功能设置，请稍后切换页面');
  state.view = view;
  state.selected.clear();
  tableWrap.scrollLeft = 0;
  document.querySelectorAll('.tab').forEach(item => {
    const active = item.dataset.view === view;
    item.classList.toggle('active', active);
    if (active) item.setAttribute('aria-current', 'page'); else item.removeAttribute('aria-current');
  });
  await load();
}

async function openCapability(key) {
  if (capabilityBusy) return;
  if (key === 'automation') return openAutomationSettings();
  if (!state.capabilities.features?.find(item => item.key === key)?.enabled) return;
  if (key === 'batch_import') {await navigateToView('accounts'); importButton.click(); return;}
  if (key === 'check_active') {await navigateToView('accounts'); checkAllButton.focus(); return;}
  if (key === 'vip_management') {await navigateToView('users'); return;}
  await navigateToView('tools');
  const account = {join_group:'join_group',change_2fa:'two_fa',kick_devices:'kick',prevent_recovery:'prevent_recovery',privacy_config:'privacy',convert_api:'current_api',bidirectional_test:'bidirectional',check_material:'material',clean_account:'clean',destroy_session:'destroy',passkey:'passkey_create',okpay_balance:'okpay',export_session:'export_material'}[key];
  const file = {merge_packs:'merge',unpack_tool:'unpack',format_convert:'session_to_tdata',check_ban:'check_ban',regtime:'regtime'}[key];
  let target;
  if (account) {target = document.querySelector('#account-tool'); target.value = account; updateAccountToolOptions();}
  else if (file) {target = document.querySelector('#file-tool'); target.value = file; updateFileToolOptions();}
  else target = document.querySelector(key === 'broadcast' ? '#broadcast-message' : '#phone-login-phone');
  target.scrollIntoView({block:'center', behavior:'instant'}); target.focus({preventScroll:true});
}

function renderUsers() {
  thead.innerHTML = '<tr><th>Telegram ID</th><th>名称</th><th>用户名</th><th>权限</th><th>操作</th></tr>';
  tbody.innerHTML = state.users.map(item => `<tr><td class="mono">${escapeHtml(item.id)}</td><td>${escapeHtml(item.full_name)}</td><td>${item.username ? '@' + escapeHtml(item.username) : '—'}</td><td><span class="status ${item.status === 'vip' ? 'alive' : 'unknown'}"><i></i>${item.status.toUpperCase()}</span></td><td class="row-actions">${actionButton('user-status', item.id, `设为 ${item.status === 'vip' ? 'FREE' : 'VIP'}`, 'user-cog')}</td></tr>`).join('');
  document.querySelectorAll('[data-action="user-status"]').forEach(button => {button.dataset.status = state.users.find(item => String(item.id) === button.dataset.id)?.status === 'vip' ? 'free' : 'vip';});
  empty.hidden = state.users.length > 0;
  refreshIcons();
}

function renderAudit() {
  auditLog.innerHTML = state.audit.length ? state.audit.map(item => `<div class="log-entry"><span class="log-time">${dateText(item.created_at)}</span><span class="log-action">${escapeHtml(item.action)}</span><span class="log-target">${escapeHtml(item.target || '—')}</span><span class="log-detail">${escapeHtml(JSON.stringify(item.detail || {}))}</span></div>`).join('') : '<div class="empty-state">暂无操作日志</div>';
}

function renderProxies() {
  renderProxyAutomation();
  const summary = state.proxies.summary || {};
  const metrics = [
    ['总节点', summary.total || 0],
    ['已启用', summary.active || 0],
    ['已停用', summary.disabled || 0],
    ['已过期', summary.expired || 0]
  ];
  proxyMetrics.innerHTML = metrics.map(([label, value]) => `<div class="proxy-metric"><span>${label}</span><strong>${value}</strong></div>`).join('');
  proxySampleButton.disabled = proxyClearing || state.proxyTesting || proxyImportButton.disabled || Number(summary.active || 0) === 0;
  proxyClearButton.disabled = proxyClearing || state.proxyTesting || proxyImportButton.disabled || Number(summary.total || 0) === 0;

  if (state.proxyTestResult) {
    const result = state.proxyTestResult;
    const failed = (result.results || []).filter(item => !item.connected);
    const failureList = failed.length ? `<div class="proxy-test-failures">${failed.slice(0, 10).map(item => `<span title="${escapeHtml(item.error || 'ConnectionFailed')}">${escapeHtml(item.endpoint)} · ${escapeHtml(item.error || 'ConnectionFailed')}</span>`).join('')}</div>` : '';
    proxyTestResult.innerHTML = `<div class="proxy-test-counts"><strong>检测 ${result.sampled || 0}</strong><span>可用 ${result.connected || 0}</span><span>失败 ${result.failed || 0}</span><span>已删除 ${result.deleted || 0}</span></div>${failureList}`;
    proxyTestResult.hidden = false;
  } else {
    proxyTestResult.hidden = true;
    proxyTestResult.innerHTML = '';
  }

  const query = state.proxyQuery.trim().toLowerCase();
  const filtered = (state.proxies.items || []).filter(item => !query || `${item.endpoint} ${item.id} ${item.status}`.toLowerCase().includes(query));
  const pageSize = 50;
  const pages = Math.max(1, Math.ceil(filtered.length / pageSize));
  state.proxyPage = Math.min(Math.max(1, state.proxyPage), pages);
  const pageItems = filtered.slice((state.proxyPage - 1) * pageSize, state.proxyPage * pageSize);
  const statusLabels = {active: '启用', disabled: '停用', expired: '过期'};
  const statusStyles = {active: 'ok', disabled: 'pending', expired: 'fail'};
  proxyTableBody.innerHTML = pageItems.length ? pageItems.map(item => `<tr>
    <td class="proxy-node"><strong>${escapeHtml(item.endpoint)}</strong><small>${escapeHtml(item.id)}</small></td>
    <td>${escapeHtml(String(item.scheme || 'http').toUpperCase())}</td>
    <td>${item.expires_at ? dateText(Number(item.expires_at) * 1000) : '未设置到期'}</td>
    <td><span class="badge ${statusStyles[item.status] || 'pending'}">${statusLabels[item.status] || escapeHtml(item.status)}</span></td>
    <td><div class="proxy-row-actions"><input class="proxy-toggle" type="checkbox" data-proxy-action="toggle" data-id="${escapeHtml(item.id)}" aria-label="启用或停用代理" title="启用或停用代理" ${item.enabled ? 'checked' : ''}><button class="btn danger icon-button" type="button" data-proxy-action="delete" data-id="${escapeHtml(item.id)}" data-endpoint="${escapeHtml(item.endpoint)}" aria-label="删除代理" title="删除代理"><i data-lucide="trash-2"></i></button></div></td>
  </tr>`).join('') : '<tr><td colspan="5"><div class="empty-state">没有符合条件的代理</div></td></tr>';
  proxyPageInfo.textContent = `${filtered.length} 条 · 第 ${state.proxyPage} / ${pages} 页`;
  document.querySelector('#proxy-prev').disabled = state.proxyPage <= 1;
  document.querySelector('#proxy-next').disabled = state.proxyPage >= pages;
  refreshIcons();
}

function renderProxyAutomation() {
  const info = state.proxyAutomation || {status: 'pending'};
  const statuses = {pending: '等待首次检测', completed: '自动检测正常', running: '正在自动检测',
    protected: '网络异常，暂停清理', error: '检测异常，等待重试', overdue: '检测延迟',
    disabled: '自动检测已关闭', unavailable: '暂时无法读取状态'};
  const warning = ['protected', 'error', 'overdue', 'unavailable'].includes(info.status);
  const detail = [];
  if (info.enabled) detail.push(`每 ${info.interval_minutes} 分钟抽测 ${info.sample_size} 条`);
  const result = info.last_result;
  if (result) detail.push(`上次：检测 ${result.sampled || 0} · 可用 ${result.connected || 0} · 失败 ${result.failed || 0} · 清理 ${result.deleted || 0}`);
  if (info.finished_at) detail.push(`完成于 ${dateText(info.finished_at * 1000)}`);
  if (info.enabled && info.next_check_at && info.status !== 'running') detail.push(`下次计划 ${dateText(info.next_check_at * 1000)}`);
  if (info.status === 'protected') detail.push('Telegram 直连也未通过，本轮保留节点，1 分钟后重试');
  if (info.status === 'error') detail.push(`错误类型：${info.error_type || 'Unknown'}，1 分钟后重试`);
  if (info.status === 'overdue') detail.push('服务恢复运行后会补检');
  document.querySelector('#proxy-automation-status').innerHTML = `<strong class="${warning ? 'proxy-auto-warning' : ''}"><i data-lucide="${warning ? 'triangle-alert' : info.enabled ? 'shield-check' : 'pause-circle'}"></i>${statuses[info.status] || '等待检测'}</strong><div>${detail.map(text => `<span>${escapeHtml(text)}</span>`).join('')}</div>`;
}

let proxyStatusLoading = false;
async function refreshProxyAutomation() {
  if (proxyStatusLoading || document.hidden || state.view !== 'proxies' || proxyClearing || state.proxyTesting || proxyImportButton.disabled) return;
  proxyStatusLoading = true;
  try {
    const info = await api('/api/proxies/automation');
    const changed = info.finished_at !== state.proxyAutomation?.finished_at;
    if (state.view !== 'proxies') return;
    state.proxyAutomation = info;
    if (changed) state.proxies = await api('/api/proxies');
    if (state.view === 'proxies') renderProxies();
  } catch (_error) {
    state.proxyAutomation = {status: 'unavailable'};
    if (state.view === 'proxies') { renderProxyAutomation(); refreshIcons(); }
  } finally { proxyStatusLoading = false; }
}

function renderToolAccounts() {
  const body = document.querySelector('#tool-account-list');
  const validIds = new Set(state.accounts.map(item => String(item.id)));
  state.toolSelected = new Set([...state.toolSelected].filter(id => validIds.has(id)));
  document.querySelector('#tool-account-count').textContent = `${state.accounts.length} 个账号`;
  body.innerHTML = state.accounts.length ? state.accounts.map(item => {
    const id = String(item.id);
    return `<label class="tool-account-option"><input class="tool-account-checkbox" type="checkbox" value="${escapeHtml(id)}" ${state.toolSelected.has(id) ? 'checked' : ''}><span><strong>${escapeHtml(item.phone || item.display_phone || id)}${item.premium === true ? ' <em>会员</em>' : ''}</strong><small>${escapeHtml(item.note || id)}</small></span></label>`;
  }).join('') : '<div class="empty-state">暂无可操作账号</div>';
  document.querySelector('#run-account-tool').disabled = state.toolRunning || cleanupBusy || joinBusy || state.toolSelected.size === 0;
}

function renderFileAccounts() {
  const body = document.querySelector('#file-account-list');
  const validIds = new Set(state.accounts.map(item => String(item.id)));
  state.fileSelected = new Set([...state.fileSelected].filter(id => validIds.has(id)));
  body.innerHTML = state.accounts.length ? state.accounts.map(item => {
    const id = String(item.id);
    return `<label class="tool-account-option"><input class="file-account-checkbox" type="checkbox" value="${escapeHtml(id)}" ${state.fileSelected.has(id) ? 'checked' : ''}><span><strong>${escapeHtml(item.phone || item.display_phone || id)}${item.premium === true ? ' <em>会员</em>' : ''}</strong><small>${escapeHtml(item.note || id)}</small></span></label>`;
  }).join('') : '<div class="empty-state">暂无可操作账号</div>';
  const allSelected = state.accounts.length > 0 && state.accounts.every(item => state.fileSelected.has(String(item.id)));
  document.querySelector('#select-file-accounts').textContent = allSelected ? '取消全选' : '全选';
}

function updateAccountToolOptions() {
  const tool = document.querySelector('#account-tool').value;
  document.querySelector('#tool-two-fa-options').hidden = tool !== 'two_fa';
  document.querySelector('#tool-recovery-options').hidden = tool !== 'prevent_recovery';
  document.querySelector('#tool-privacy-options').hidden = tool !== 'privacy';
  document.querySelector('#tool-clean-options').hidden = tool !== 'clean';
}

function updateFileToolOptions() {
  const tool = document.querySelector('#file-tool').value;
  const uploadField = document.querySelector('#file-upload-field');
  const accountField = document.querySelector('#file-account-field');
  const input = document.querySelector('#tool-files');
  const banMode = tool === 'check_ban';
  const sourceInput = document.querySelector('input[name="file-source"]:checked');
  const supportsLibrary = ['merge', 'unpack', 'session_to_tdata'].includes(tool);
  let source = sourceInput?.value || 'upload';
  if (!supportsLibrary && source === 'account_library') {
    source = 'upload';
    document.querySelector('input[name="file-source"][value="upload"]').checked = true;
  }
  document.querySelectorAll('.source-option').forEach(option => {
    const radio = option.querySelector('input');
    option.classList.toggle('active', radio.checked);
    radio.disabled = banMode ? radio.value !== 'upload' : (radio.value === 'account_library' && !supportsLibrary);
  });
  const libraryMode = source === 'account_library';
  uploadField.hidden = banMode || libraryMode;
  accountField.hidden = !libraryMode;
  input.required = !banMode && !libraryMode;
  input.multiple = tool === 'merge';
  input.accept = tool === 'passkey_login' ? '.zip,.Passkey,application/zip' : '.zip,application/zip';
  document.querySelector('#unpack-format-field').hidden = tool !== 'unpack';
  document.querySelector('#ban-phones-field').hidden = !banMode;
}

function renderTools() {
  renderToolAccounts();
  renderFileAccounts();
  updateAccountToolOptions();
  updateFileToolOptions();
  refreshIcons();
}

function render() {
  document.querySelector('#nav-account-count').textContent = state.accounts.length || '';
  const overview = state.view === 'overview';
  const tools = state.view === 'tools';
  overviewView.hidden = !overview;
  toolsView.hidden = !tools;
  workspaceView.hidden = overview || tools;
  if (overview) {
    renderStats();
    renderTasks();
    renderAutomation();
    refreshIcons();
    return;
  }
  if (tools) {
    renderTools();
    return;
  }
  const accounts = state.view === 'accounts';
  const proxies = state.view === 'proxies';
  const audit = state.view === 'audit';
  const capabilities = state.view === 'capabilities';
  document.querySelector('#account-tools').hidden = !accounts;
  document.querySelector('#account-group-bar').hidden = !accounts;
  document.querySelector('#heading-actions').hidden = !accounts;
  tableWrap.hidden = proxies || audit || capabilities;
  proxySummary.hidden = !proxies;
  capabilitiesSummary.hidden = !capabilities;
  auditLog.hidden = !audit;
  document.querySelector('#view-title').textContent = {accounts: '账号列表', capabilities: '功能中心', proxies: '代理池', audit: '操作日志', users: 'Bot 用户'}[state.view];
  document.querySelector('#view-subtitle').textContent = {accounts: '检查会话状态、编辑备注，并查看每个账号的处理结果。', capabilities: '关闭后拦截新请求；自动任务在下次执行时检查。', proxies: '管理 Telegram 账号任务随机使用的持久化代理池。', audit: '显示管理面板的安全审计记录。', users: '管理使用机器人的 Telegram 用户和 VIP 权限。'}[state.view];
  if (state.view === 'accounts') renderAccounts();
  if (state.view === 'users') renderUsers();
  if (state.view === 'audit') renderAudit();
  if (state.view === 'proxies') renderProxies();
  if (state.view === 'capabilities') renderCapabilities();
  refreshIcons();
}

let viewRequest = 0;
async function load() {
  if (capabilityBusy) return;
  const request = ++viewRequest;
  const view = state.view;
  if (view === 'accounts') {state.groupsReady = false; renderGroupControls();}
  if (view === 'overview') {
    setOverviewPhase('loading');
    overviewView.hidden = false;
    workspaceView.hidden = toolsView.hidden = true;
    document.querySelector('#tasks-body').innerHTML = document.querySelector('#automation-body').innerHTML = '<div class="empty-state">正在加载...</div>';
  }
  else if (state.view === 'audit') auditLog.innerHTML = '<div class="loading">正在加载...</div>';
  else if (state.view === 'proxies') proxyTableBody.innerHTML = '<tr><td class="loading" colspan="5">正在加载...</td></tr>';
  else tbody.innerHTML = '<tr><td class="loading" colspan="10">正在加载...</td></tr>';
  try {
    if (state.view === 'overview') {
      const [accounts, stats, capabilities] = await Promise.all([api('/api/accounts'), api('/api/stats'), api('/api/capabilities')]);
      if (request !== viewRequest) return;
      state.accounts = accounts.items;
      state.stats = stats;
      state.capabilities = capabilities;
    } else if (state.view === 'tools') {
      const accounts = await api('/api/accounts');
      if (request !== viewRequest) return;
      state.accounts = accounts.items;
    } else if (state.view === 'accounts') {
      const [accounts, groups] = await Promise.allSettled([api('/api/accounts'), api('/api/account-groups')]);
      if (request !== viewRequest) return;
      if (accounts.status !== 'fulfilled') throw accounts.reason;
      state.accounts = accounts.value.items;
      if (groups.status === 'fulfilled') {
        state.accountGroups = groups.value;
        state.groupsReady = true;
      } else {
        state.groupFilter = 'all';
        notify(groups.reason.message || '分组读取失败，请刷新后重试', true);
      }
    } else if (state.view === 'capabilities') {
      const result = await api('/api/capabilities');
      if (request !== viewRequest) return;
      state.capabilities = result;
      capabilitiesReady = true;
      document.querySelector('#capability-feedback').textContent = '';
      document.querySelector('#capability-feedback').classList.remove('error');
    } else if (state.view === 'proxies') {
      const [result, automation] = await Promise.all([api('/api/proxies'), api('/api/proxies/automation').catch(() => ({status: 'unavailable'}))]);
      if (request !== viewRequest) return;
      state.proxies = result;
      state.proxyAutomation = automation;
    } else {
      const result = await api(`/api/${view}`);
      if (request !== viewRequest) return;
      state[view] = result.items;
    }
    render();
    if (view === 'overview') setOverviewPhase('ready');
  } catch (error) {
    if (request !== viewRequest) return;
    const message = escapeHtml(error.message || '服务暂时不可用');
    if (state.view === 'overview') {
      setOverviewPhase('error');
      document.querySelector('#tasks-body').innerHTML = `<div class="empty-state error-state">无法加载持久化数据：${message}</div>`;
      document.querySelector('#automation-body').innerHTML = '<div class="empty-state">未取得任务配置</div>';
      return;
    } else if (state.view === 'accounts' || state.view === 'tools') {
      tbody.innerHTML = `<tr><td class="loading error-state" colspan="10">无法加载账号数据：${message}</td></tr>`;
    } else if (state.view === 'audit') {
      auditLog.innerHTML = `<div class="empty-state error-state">无法加载审计日志：${message}</div>`;
    } else if (state.view === 'proxies') {
      proxyTableBody.innerHTML = `<tr><td class="loading error-state" colspan="5">无法加载代理池：${message}</td></tr>`;
    } else if (state.view === 'capabilities') {
      capabilitiesReady = false;
      render();
      document.querySelector('#capability-feedback').textContent = '无法读取功能设置：' + error.message;
      document.querySelector('#capability-feedback').classList.add('error');
    }
    notify(error.message, true);
  }
}

async function submitProxyImport(event) {
  event.preventDefault();
  if (proxyClearing || state.proxyTesting) return;
  if (!proxyImportForm.reportValidity()) return;
  proxyImportButton.disabled = true;
  proxyClearButton.disabled = true;
  renderProxies();
  const original = proxyImportButton.innerHTML;
  proxyImportButton.textContent = '正在添加...';
  try {
    const files = Array.from(proxyFile.files);
    if (files.length > 20) throw new Error('一次最多上传 20 个 TXT 文件');
    if (files.some(file => file.size > 5 * 1024 * 1024)) throw new Error('每个 TXT 文件不能超过 5 MB');
    if (files.some(file => !file.name.toLowerCase().endsWith('.txt'))) throw new Error('请选择 TXT 文件');
    if (files.reduce((total, file) => total + file.size, 0) > 20 * 1024 * 1024) throw new Error('TXT 文件总大小不能超过 20 MB');
    const manualText = proxyInput.value.trim();
    if (!manualText && !files.length) throw new Error('请粘贴代理或选择 TXT 文件');
    const formData = new FormData();
    formData.append('proxies', manualText);
    files.forEach(file => formData.append('file', file));
    const result = await uploadApi('/api/proxies/import', formData);
    proxyInput.value = '';
    proxyFile.value = '';
    const warnings = result.invalid ? `，无效 ${result.invalid} 条` : '';
    const sourceLabels = {manual: '手动', file: 'TXT 1'};
    files.forEach((_file, index) => { if (index) sourceLabels[`file_${index + 1}`] = `TXT ${index + 1}`; });
    const sourceResults = Object.entries(result.source_results || {});
    const sourceSummary = sourceResults.slice(0, 3).map(([source, counts]) =>
      `${sourceLabels[source] || source}：添加 ${counts.added} / 重复 ${counts.duplicates} / 无效 ${counts.invalid}`
    ).join('；') + (sourceResults.length > 3 ? `；另 ${sourceResults.length - 3} 个来源已合并` : '');
    notify(`${files.length ? `已处理 ${files.length} 个 TXT，` : ''}已添加 ${result.added} 条，重复 ${result.duplicates} 条${warnings}${sourceSummary ? `（${sourceSummary}）` : ''}`, result.invalid > 0);
    state.proxyPage = 1;
    await load();
  } catch (error) {
    notify(error.message, true);
  } finally {
    proxyImportButton.disabled = false;
    proxyImportButton.innerHTML = original;
    renderProxies();
  }
}

async function sampleTestProxies() {
  if (proxyClearing || state.proxyTesting || proxyImportButton.disabled) return;
  const sampleSize = Number(proxySampleSize.value);
  if (!Number.isInteger(sampleSize) || sampleSize < 1 || sampleSize > 50) {
    notify('抽样数量必须为 1-50 的整数', true);
    return;
  }
  if (!await confirmAction('抽样检测并清理', `将随机检测 ${sampleSize} 条已启用代理，连续两次连接失败的节点会自动删除。`)) return;
  state.proxyTesting = true;
  proxyImportButton.disabled = true;
  proxyClearButton.disabled = true;
  renderProxies();
  const original = proxySampleButton.innerHTML;
  proxySampleButton.disabled = true;
  proxySampleButton.textContent = '正在检测...';
  try {
    state.proxyTestResult = await api('/api/proxies/sample-test', {
      method: 'POST',
      body: JSON.stringify({sample_size: sampleSize})
    });
    const result = state.proxyTestResult;
    notify(`检测 ${result.sampled} 条，可用 ${result.connected} 条，已删除 ${result.deleted} 条`, result.failed > 0);
    await load();
  } catch (error) {
    notify(error.message, true);
  } finally {
    state.proxyTesting = false;
    proxyImportButton.disabled = false;
    proxySampleButton.innerHTML = original;
    renderProxies();
  }
}

async function updateProxy(proxyId, enabled, checkbox) {
  if (proxyClearing) return;
  checkbox.disabled = true;
  try {
    await api(`/api/proxies/${proxyId}`, {
      method: 'PATCH',
      body: JSON.stringify({enabled})
    });
    notify(`代理已${enabled ? '启用' : '停用'}`);
    await load();
  } catch (error) {
    checkbox.checked = !enabled;
    notify(error.message, true);
  } finally {
    checkbox.disabled = false;
  }
}

async function removeProxy(proxyId, endpoint, button) {
  if (proxyClearing) return;
  if (!await confirmAction('删除代理', `从代理池删除节点 ${endpoint}。`)) return;
  button.disabled = true;
  try {
    await api(`/api/proxies/${proxyId}`, {
      method: 'DELETE',
      body: JSON.stringify({confirm: proxyId})
    });
    notify('代理已删除');
    await load();
  } catch (error) {
    notify(error.message, true);
  } finally {
    button.disabled = false;
  }
}

async function clearAllProxies() {
  if (proxyClearing || state.proxyTesting || proxyImportButton.disabled) return;
  const total = Number(state.proxies.summary?.total || 0);
  if (!total) return;
  if (!await confirmAction('删除全部代理', `将删除代理池中的全部 ${total} 条节点，包括其他分页及搜索未显示的节点。此操作无法撤销。`)) return;
  proxyClearing = true;
  proxyImportButton.disabled = true;
  const original = proxyClearButton.innerHTML;
  proxyClearButton.textContent = '正在清空...';
  renderProxies();
  try {
    const result = await api('/api/proxies', {method: 'DELETE', body: JSON.stringify({confirm: 'all'})});
    state.proxies = {items: [], summary: result.summary};
    state.proxyTestResult = null;
    state.proxyPage = 1;
    state.proxyQuery = '';
    proxySearch.value = '';
    renderProxies();
    notify(`已删除全部 ${result.deleted} 条代理`);
    await load();
  } catch (error) {
    notify(error.message, true);
  } finally {
    proxyClearing = false;
    proxyImportButton.disabled = false;
    proxyClearButton.innerHTML = original;
    renderProxies();
  }
}

async function noteInput(item) {
  const dialog = document.querySelector('#note-dialog');
  const input = document.querySelector('#note-value');
  document.querySelector('#note-account').textContent = item.phone || item.display_phone || item.id;
  input.value = item.note || '';
  dialog.showModal();
  input.focus();
  refreshIcons();
  return new Promise(resolve => dialog.addEventListener('close', () => resolve(dialog.returnValue === 'confirm' ? input.value : null), {once: true}));
}

async function periodicKickInput(item, batchEnabled = null) {
  const dialog = document.querySelector('#periodic-kick-dialog');
  const form = document.querySelector('#periodic-kick-form');
  const enabled = document.querySelector('#periodic-kick-enabled');
  const interval = document.querySelector('#periodic-kick-interval');
  const current = item?.periodic_kick || {};
  document.querySelector('#periodic-kick-account').textContent = item
    ? (item.phone || item.display_phone || item.id)
    : '批量配置所选账号';
  enabled.checked = batchEnabled === null ? current.enabled === true : batchEnabled;
  interval.value = batchEnabled === null && current.interval_hours ? current.interval_hours : '';
  dialog.showModal();
  refreshIcons();
  return new Promise(resolve => {
    let settled = false;
    const cancel = document.querySelector('#cancel-periodic-kick');
    const close = (value, closeDialog = true) => {
      if (settled) return;
      settled = true;
      cancel.removeEventListener('click', cancelHandler);
      form.removeEventListener('submit', submitHandler);
      dialog.removeEventListener('close', closeHandler);
      if (closeDialog) dialog.close(value ? 'confirm' : 'cancel');
      resolve(value);
    };
    const cancelHandler = () => close(null);
    const closeHandler = () => close(null, false);
    const submitHandler = event => {
      event.preventDefault();
      if (!form.reportValidity()) return;
      const raw = interval.value.trim();
      close({enabled: enabled.checked, interval_hours: raw ? Number(raw) : null});
    };
    cancel.addEventListener('click', cancelHandler);
    form.addEventListener('submit', submitHandler);
    dialog.addEventListener('close', closeHandler);
  });
}

async function confirmAction(title, copy) {
  const dialog = document.querySelector('#confirm-dialog');
  dialog.returnValue = '';
  document.querySelector('#confirm-title').textContent = title;
  document.querySelector('#confirm-copy').textContent = copy;
  dialog.showModal();
  return new Promise(resolve => dialog.addEventListener('close', () => resolve(dialog.returnValue === 'confirm'), {once: true}));
}

async function joinAccountsToGroup(ids) {
  if (joinBusy || state.batchRunning || state.toolRunning || cleanupBusy) return;
  if (!ids.length || ids.length > 100) return notify('请选择 1 到 100 个账号', true);
  const dialog = document.querySelector('#join-group-dialog');
  const target = document.querySelector('#join-group-target');
  const interval = document.querySelector('#join-group-interval');
  joinBusy = true;
  updateBatchControls();
  renderToolAccounts();
  try {
    target.value = '';
    interval.value = '3';
    dialog.returnValue = '';
    document.querySelector('#join-group-summary').textContent = `已选择 ${ids.length} 个账号`;
    dialog.showModal();
    target.focus();
    refreshIcons();
    const confirmed = await new Promise(resolve => dialog.addEventListener('close', () => resolve(dialog.returnValue === 'confirm'), {once: true}));
    if (!confirmed) return;
    const options = {target: target.value.trim(), interval_seconds: Number(interval.value), confirmed: true};
    if (!options.target) return notify('请输入目标群组', true);
    const created = await api('/api/tools/account-jobs', {method: 'POST', body: JSON.stringify({tool: 'join_group', account_ids: ids, options})});
    const job = await pollToolJob(created.job_id, 1800);
    const result = job.result || {};
    notify(job.status === 'failed' ? (job.error || '入群任务中断') : `入群处理结束：已加入或已是成员 ${result.succeeded || 0}，待审批 ${result.pending || 0}，失败 ${result.failed || 0}`, job.status === 'failed' || result.failed > 0);
  } catch (error) {
    notify(error.message, true);
  } finally {
    joinBusy = false;
    updateBatchControls();
    renderToolAccounts();
  }
}

async function operationInput(action, target) {
  const dialog = document.querySelector('#operation-dialog');
  const oldField = document.querySelector('#operation-old-field');
  const newField = document.querySelector('#operation-new-field');
  const oldInput = document.querySelector('#operation-old-value');
  const newInput = document.querySelector('#operation-new-value');
  const ids = Array.isArray(target) ? target : [target];
  const targetText = ids.length > 1 ? `已选择 ${ids.length} 个账号` : `账号 ${ids[0]}`;
  document.querySelector('#operation-account-name').value = ids.length > 1 ? `batch-${ids.length}` : ids[0];
  oldInput.value = '';
  newInput.value = '';
  const isTwoFa = action === 'two-fa';
  document.querySelector('#operation-title').textContent = isTwoFa ? '修改 2FA' : '防找回';
  document.querySelector('#operation-copy').textContent = isTwoFa ? targetText : `${targetText}将按顺序生成新会话并退出旧会话。`;
  document.querySelector('#operation-old-label').textContent = isTwoFa ? '旧 2FA（可选）' : '当前 2FA（可选）';
  oldField.hidden = false;
  newField.hidden = !isTwoFa;
  newInput.required = isTwoFa;
  dialog.showModal();
  refreshIcons();
  return new Promise(resolve => dialog.addEventListener('close', () => {
    if (dialog.returnValue !== 'confirm') return resolve(null);
    if (isTwoFa && !newInput.value.trim()) {
      notify('请输入新的 2FA 密码', true);
      return resolve(null);
    }
    resolve(isTwoFa ? {old_two_fa: oldInput.value, new_two_fa: newInput.value} : {two_fa: oldInput.value});
  }, {once: true}));
}

async function executeAccountAction(action, id, commonPayload = {}) {
  if (action === 'check') return api(`/api/accounts/${id}/check`, {method: 'POST', body: '{}'});
  if (action === 'okpay') return api(`/api/accounts/${id}/okpay-balance`, {method: 'POST', body: '{}'});
  if (action === 'kick') return api(`/api/accounts/${id}/kick`, {method: 'POST', body: JSON.stringify({confirm: id})});
  const endpoint = action === 'two-fa' ? 'two-fa' : 'prevent-recovery';
  return api(`/api/accounts/${id}/${endpoint}`, {method: 'POST', body: JSON.stringify({...commonPayload, confirm: id})});
}

async function openCurrentApi(id) {
  const popup = window.open('about:blank', '_blank');
  if (!popup) throw new Error('浏览器阻止了新窗口，请允许此站点打开新窗口');
  popup.opener = null;
  try {
    const result = await api(`/api/accounts/${id}/current-link`, {method: 'POST', body: '{}'});
    popup.location.replace(result.url);
  } catch (error) {
    popup.close();
    throw error;
  }
}

async function runBatchOperation() {
  const ids = [...state.selected];
  const action = batchAction.value;
  if (!ids.length || !action || state.batchRunning || cleanupBusy || joinBusy) return;

  if (action === 'join-group') {
    await joinAccountsToGroup(ids);
    return;
  }

  if (action === 'set-group') {
    await openGroupAssignment(ids);
    return;
  }

  if (action === 'clean-account') {
    await cleanAccounts(ids);
    return;
  }

  let commonPayload = {};
  if (action === 'periodic-kick-enable' || action === 'periodic-kick-disable') {
    const periodicPayload = await periodicKickInput(
      null,
      action === 'periodic-kick-enable'
    );
    if (!periodicPayload) return;
    state.batchRunning = true;
    updateBatchControls();
    try {
      const result = await api('/api/accounts/periodic-kick', {
        method: 'PATCH',
        body: JSON.stringify({account_ids: ids, ...periodicPayload})
      });
      notify(`周期踢设备批量设置完成：成功 ${result.succeeded}，失败 ${result.failed}`, result.failed > 0);
    } catch (error) {
      notify(error.message, true);
    } finally {
      state.batchRunning = false;
      state.selected.clear();
      batchAction.value = '';
      await load();
    }
    return;
  }
  if (action === 'export-material') {
    if (!await confirmAction('导出 Session/JSON', `将导出 ${ids.length} 个账号当前在 Supabase 中保存的最新 Session 和 JSON。`)) return;
    state.batchRunning = true;
    updateBatchControls();
    try {
      const created = await api('/api/tools/account-jobs', {method: 'POST', body: JSON.stringify({tool: 'export_material', account_ids: ids, options: {}})});
      const job = await pollToolJob(created.job_id);
      const result = job.result || {};
      notify(`Session/JSON 导出完成：成功 ${result.succeeded || 0}，失败 ${result.failed || 0}`, job.status === 'failed' || (result.failed || 0) > 0);
    } catch (error) {
      notify(error.message, true);
    } finally {
      state.batchRunning = false;
      state.selected.clear();
      batchAction.value = '';
      await load();
    }
    return;
  }
  if (action === 'two-fa' || action === 'prevent-recovery') {
    commonPayload = await operationInput(action, ids);
    if (!commonPayload) return;
  } else {
    const labels = {check: '检查账号', kick: '踢除其他设备', okpay: '查询 OKPay 余额'};
    const copy = action === 'kick'
      ? `将按顺序踢除 ${ids.length} 个账号的其他 Telegram 授权设备。`
      : action === 'okpay'
        ? `将按顺序使用 ${ids.length} 个账号向 @Okpay 查询余额。`
        : `将按顺序检查 ${ids.length} 个账号的会话状态。`;
    if (!await confirmAction(labels[action], copy)) return;
  }

  state.batchRunning = true;
  let succeeded = 0;
  let failed = 0;
  updateBatchControls();
  try {
    for (let index = 0; index < ids.length; index += 1) {
      selectedCount.textContent = `处理中 ${index + 1}/${ids.length}`;
      try {
        const result = await executeAccountAction(action, ids[index], commonPayload);
        if (action === 'check' ? result.status !== 'alive' : result.ok === false) failed += 1;
        else succeeded += 1;
      } catch (_error) {
        failed += 1;
      }
    }
    notify(`批量操作完成：成功 ${succeeded}，失败 ${failed}`, failed > 0);
  } finally {
    state.batchRunning = false;
    state.selected.clear();
    batchAction.value = '';
    await load();
  }
}

async function checkAllAccounts() {
  const ids = state.accounts.map(item => String(item.id));
  if (!ids.length || state.batchRunning) return;
  const label = checkAllButton.querySelector('span');
  const originalLabel = label.textContent;
  state.batchRunning = true;
  let succeeded = 0;
  let failed = 0;
  updateBatchControls();
  try {
    for (let index = 0; index < ids.length; index += 1) {
      label.textContent = `检查 ${index + 1}/${ids.length}`;
      selectedCount.textContent = `处理中 ${index + 1}/${ids.length}`;
      try {
        const result = await executeAccountAction('check', ids[index]);
        if (result.status === 'alive') succeeded += 1;
        else failed += 1;
      } catch (_error) {
        failed += 1;
      }
    }
    notify(`全部检查完成：成功 ${succeeded}，失败 ${failed}`, failed > 0);
  } finally {
    label.textContent = originalLabel;
    state.batchRunning = false;
    await load();
  }
}

function wait(delay) {
  return new Promise(resolve => setTimeout(resolve, delay));
}

async function pollImport(jobId) {
  for (let attempt = 0; attempt < 180; attempt += 1) {
    const job = await api(`/api/accounts/import/${encodeURIComponent(jobId)}`);
    if (job.status === 'complete') return job.result;
    if (job.status === 'failed') throw new Error(job.error || '账号导入失败');
    if (job.progress?.total) {
      const current = job.progress.current || 0;
      const filename = job.progress.filename ? `：${job.progress.filename}` : '';
      document.querySelector('#import-progress span').textContent = `正在处理第 ${current}/${job.progress.total} 个 ZIP${filename}`;
    }
    await wait(2000);
  }
  throw new Error('导入仍在后台处理中，请稍后刷新查看');
}

async function pollPhoneImport(jobId) {
  for (let attempt = 0; attempt < 900; attempt += 1) {
    const job = await api(`/api/tools/jobs/${encodeURIComponent(jobId)}`);
    const progress = job.progress || {};
    if (job.status === 'complete' || job.status === 'failed') return job;
    if (progress.total) {
      document.querySelector('#import-progress span').textContent = `正在登录并导入第 ${progress.completed || 0}/${progress.total} 个账号`;
    }
    await wait(2000);
  }
  throw new Error('手机号导入仍在后台处理中，请稍后返回查看');
}

function updateImportSource() {
  const phoneMode = importSource.value === 'phone_api';
  document.querySelector('#import-zip-fields').hidden = phoneMode;
  document.querySelector('#import-phone-fields').hidden = !phoneMode;
  importArchive.disabled = phoneMode;
  importArchive.required = !phoneMode;
  document.querySelector('#import-mode').disabled = phoneMode;
  document.querySelector('#import-two-fa').disabled = phoneMode;
  importPhoneEntries.disabled = !phoneMode;
  importPhoneFile.disabled = !phoneMode;
  document.querySelector('#import-two-fa-field').hidden = phoneMode || document.querySelector('#import-mode').value !== 'manual';
}

async function readPhoneImportEntries() {
  const file = importPhoneFile.files[0];
  if (file && file.size > 1024 * 1024) throw new Error('TXT 文件不能超过 1 MB');
  const fileText = file ? await file.text() : '';
  const entries = [importPhoneEntries.value.trim(), fileText.trim()].filter(Boolean).join('\n');
  const lines = entries.split(/\r?\n/).map(line => line.trim()).filter(line => line && !line.startsWith('#'));
  if (!lines.length) throw new Error('请输入或选择手机号/API账号内容');
  if (lines.length > 50) throw new Error('一次最多导入 50 个账号');
  if (lines.some(line => !/(----|\|)/.test(line))) throw new Error('请使用 手机号----API地址[----2FA] 或 手机号|API地址[|2FA] 格式');
  return {entries, count: lines.length};
}

function resetImportDialog() {
  importForm.reset();
  updateImportSource();
  document.querySelector('#import-progress').hidden = true;
  document.querySelector('#import-result').hidden = true;
  document.querySelector('#submit-import').disabled = false;
  document.querySelector('#cancel-import').textContent = '取消';
}

async function submitImport(event) {
  event.preventDefault();
  const progress = document.querySelector('#import-progress');
  const resultBox = document.querySelector('#import-result');
  const submitButton = document.querySelector('#submit-import');
  const cancelButton = document.querySelector('#cancel-import');
  submitButton.disabled = true;
  cancelButton.disabled = true;
  progress.hidden = false;
  resultBox.hidden = true;
  try {
    if (importSource.value === 'phone_api') {
      const payload = await readPhoneImportEntries();
      const created = await api('/api/accounts/login/batch', {
        method: 'POST',
        body: JSON.stringify({entries: payload.entries})
      });
      progress.querySelector('span').textContent = `正在登录并导入 ${payload.count} 个账号...`;
      const job = await pollPhoneImport(created.job_id);
      const result = job.result || {};
      progress.hidden = true;
      resultBox.hidden = false;
      resultBox.className = `import-result${job.status === 'failed' || result.failed ? ' warning' : ' success'}`;
      resultBox.textContent = `导入完成：总计 ${result.total || payload.count}，成功 ${result.succeeded || 0}，失败 ${result.failed || 0}；转 API 随导入完成，踢设备、改 2FA、防找回未自动执行`;
      cancelButton.textContent = '完成';
      notify(`账号导入完成：成功 ${result.succeeded || 0}，失败 ${result.failed || 0}`, job.status === 'failed' || (result.failed || 0) > 0);
      if ((result.succeeded || 0) > 0) await load();
      return;
    }
    const archives = [...importArchive.files];
    if (!archives.length) throw new Error('请选择 ZIP 号包');
    if (archives.some(archive => !archive.name.toLowerCase().endsWith('.zip'))) throw new Error('只支持 ZIP 号包');
    if (archives.length > 50) throw new Error('一次最多选择 50 个 ZIP 号包');
    const formData = new FormData(importForm);
    const created = await uploadApi('/api/accounts/import', formData);
    progress.querySelector('span').textContent = `正在转换并持久化 ${archives.length} 个 ZIP...`;
    const result = await pollImport(created.job_id);
    progress.hidden = true;
    resultBox.hidden = false;
    resultBox.className = `import-result${result.failed ? ' warning' : ' success'}`;
    const kick = result.kick || {};
    const kickText = kick.enabled
      ? `；自动踢设备成功 ${kick.succeeded || 0}，失败 ${kick.failed || 0}`
      : `；自动踢设备已关闭，跳过 ${kick.skipped || 0}`;
    resultBox.textContent = `导入完成：总计 ${result.total}，成功 ${result.succeeded}，失败 ${result.failed}${kickText}`;
    cancelButton.textContent = '完成';
    notify(`账号导入完成：成功 ${result.succeeded}，失败 ${result.failed}`, result.failed > 0);
    await load();
  } catch (error) {
    progress.hidden = true;
    resultBox.hidden = false;
    resultBox.className = 'import-result error';
    resultBox.textContent = error.message;
    submitButton.disabled = false;
    notify(error.message, true);
  } finally {
    cancelButton.disabled = false;
  }
}

function openToolJobPanel() {
  const workspaceMode = state.view === 'accounts';
  const panel = document.querySelector(workspaceMode ? '#workspace-job-panel' : '#tool-job-panel');
  panel.hidden = false;
  panel.scrollIntoView({behavior: 'smooth', block: 'nearest'});
  return panel;
}

function cleanupConfirmation(ids) {
  const target = ids.length === 1
    ? (state.accounts.find(item => String(item.id) === ids[0])?.phone || ids[0])
    : `选中的 ${ids.length} 个账号`;
  return `将清理 ${target}：退出所有频道和群组，删除全部联系人，以及全部聊天（含归档和收藏夹）。聊天记录仅从当前账号删除，不撤回对方的记录。此操作无法在面板恢复。Session、2FA、Passkey 和账号库记录保留；自己创建且无法退出的群或频道会报告失败，不会解散。是否继续？`;
}

async function cleanAccounts(ids) {
  if (cleanupBusy || joinBusy || state.batchRunning || state.toolRunning) return notify('请等待当前账号任务完成', true);
  if (!ids.length || ids.length > 100) return notify('请选择 1 到 100 个账号', true);
  cleanupBusy = true;
  updateBatchControls();
  renderToolAccounts();
  try {
    if (!await confirmAction('清理账号', cleanupConfirmation(ids))) return;
    const created = await api('/api/tools/account-jobs', {
      method: 'POST',
      body: JSON.stringify({tool: 'clean', account_ids: ids, options: {clean_type: 'account_data', confirmed: true}})
    });
    const job = await pollToolJob(created.job_id, 1800);
    const result = job.result || {};
    notify(job.status === 'failed' ? (job.error || '清理账号中断，请查看任务结果') : `清理账号结束：全部完成 ${result.succeeded || 0}，未全部完成 ${result.failed || 0}`, job.status === 'failed' || (result.failed || 0) > 0);
  } catch (error) {
    notify(error.message, true);
  } finally {
    cleanupBusy = false;
    updateBatchControls();
    renderToolAccounts();
  }
}

function cleanupResultDetails(item) {
  const detail = item.detail;
  if (detail?.scope !== 'account_data') return '';
  const errors = detail.errors || [];
  return errors.length ? `<details class="cleanup-errors" open><summary>未完成项目（${errors.length}）</summary><ul>${errors.map(error => `<li>${escapeHtml(error)}</li>`).join('')}</ul></details>` : '';
}

function renderToolJob(job) {
  openToolJobPanel();
  const workspaceMode = state.view === 'accounts';
  const stateBadge = document.querySelector(workspaceMode ? '#workspace-job-state' : '#tool-job-state');
  const status = job.status || 'processing';
  const labels = {processing: '处理中', complete: '已完成', failed: '失败'};
  const result = job.result || {};
  const incomplete = Number(result.failed || 0) > 0;
  const pending = Number(result.pending || 0);
  stateBadge.textContent = status === 'complete' && incomplete ? '有未完成项目' : status === 'complete' && pending ? '有待审批账号' : (labels[status] || status);
  stateBadge.className = `badge ${status === 'failed' || incomplete ? 'fail' : status === 'complete' && !pending ? 'ok' : 'pending'}`;
  const rows = result.results || [];
  const progress = job.progress || {};
  let summary = status === 'processing'
    ? `进度 ${progress.completed || 0}/${progress.total || result.total || 0}`
    : `成功 ${result.succeeded || 0}，失败 ${result.failed || 0}`;
  if (job.tool === 'join_group') summary += `；等待审批 ${pending}`;
  if (status === 'processing' && progress.cleanup) {
    const current = progress.cleanup;
    summary += `；${current.account_id}：${current.stage}（${current.completed}/${current.total}）`;
  }
  const download = job.artifact?.download_url
    ? `<a class="btn primary command-button" href="${escapeHtml(job.artifact.download_url)}"><i data-lucide="download"></i><span>下载 ${escapeHtml(job.artifact.filename || '结果')}</span></a>`
    : '';
  document.querySelector(workspaceMode ? '#workspace-job-body' : '#tool-job-body').innerHTML = `<div class="tool-job-summary"><strong>${escapeHtml(summary)}</strong>${download}</div>
    ${job.error ? `<div class="tool-job-error">${escapeHtml(job.error)}</div>` : ''}
    <div class="tool-result-list">${rows.map(item => {
      const approval = item.detail?.join_status === 'pending_approval';
      const account = state.accounts.find(account => String(account.id) === String(item.account_id));
      const label = job.tool === 'join_group' ? (account?.phone || account?.display_phone || item.label) : item.label;
      return `<div class="tool-result-row ${approval ? 'pending' : item.ok ? 'success' : 'failed'}"><span>${escapeHtml(label || item.account_id || '任务')}</span><strong>${approval ? '待审批' : item.ok ? '成功' : '未完成'}</strong><small>${escapeHtml(item.message || '')}${item.detail?.group_title ? ` · ${escapeHtml(item.detail.group_title)}` : ''}</small>${item.url ? `<a href="${escapeHtml(item.url)}" target="_blank" rel="noopener">打开 API</a>` : ''}${cleanupResultDetails(item)}</div>`;
    }).join('')}</div>`;
  refreshIcons();
}

async function pollToolJob(jobId, maxAttempts = 360) {
  for (let attempt = 0; attempt < maxAttempts; attempt += 1) {
    const job = await api(`/api/tools/jobs/${encodeURIComponent(jobId)}`);
    renderToolJob(job);
    if (job.status === 'complete' || job.status === 'failed') return job;
    await wait(2000);
  }
  throw new Error('任务仍在后台处理中，请稍后返回查看');
}

function phoneLoginStatusLabel(status) {
  return ({
    processing: '处理中',
    waiting_code: '等待验证码',
    waiting_2fa: '等待 2FA',
    complete: '已完成',
    failed: '失败'
  })[status] || '未开始';
}

function renderPhoneLoginJob(job) {
  state.phoneLoginJob = job;
  const status = job.status || 'processing';
  state.phoneLoginStatus = status;
  phoneLoginState.textContent = phoneLoginStatusLabel(status);
  phoneLoginState.className = `badge ${status === 'complete' ? 'ok' : status === 'failed' ? 'fail' : 'pending'}`;
  const message = job.error || job.result?.message || job.progress?.current || '';
  const download = job.artifact?.download_url
    ? `<a class="btn primary command-button" href="${escapeHtml(job.artifact.download_url)}"><i data-lucide="download"></i><span>下载 Session/JSON</span></a>`
    : '';
  const account = job.result?.results?.find(item => item.ok)?.account_id;
  phoneLoginResult.innerHTML = `${escapeHtml(message)}${account ? `<br><small>已加入账号库：${escapeHtml(account)}</small>` : ''}${download}`;
  const active = !['complete', 'failed'].includes(status);
  phoneLoginPhone.disabled = active;
  phoneLoginCodeApi.disabled = active;
  phoneLoginProbe.disabled = active;
  phoneLoginStart.disabled = active || state.phoneLoginBusy;
  phoneLoginCodeField.hidden = !['waiting_code', 'processing'].includes(status);
  phoneLoginTwoFaField.hidden = status !== 'waiting_2fa';
  phoneLoginSubmitCode.hidden = status !== 'waiting_code';
  phoneLoginFetchCode.hidden = status !== 'waiting_code' || !phoneLoginCodeApi.value.trim();
  phoneLoginSubmitTwoFa.hidden = status !== 'waiting_2fa';
  if (['complete', 'failed'].includes(status)) state.phoneLoginJobId = null;
  refreshIcons();
}

async function pollPhoneLogin(jobId) {
  for (let attempt = 0; attempt < 180; attempt += 1) {
    const job = await api(`/api/tools/jobs/${encodeURIComponent(jobId)}`);
    renderPhoneLoginJob(job);
    if (['waiting_code', 'waiting_2fa', 'complete', 'failed'].includes(job.status)) return job;
    await wait(1000);
  }
  throw new Error('登录任务仍在后台处理中，请稍后刷新查看');
}

async function submitPhoneLogin(mode) {
  if (state.phoneLoginBusy || !state.phoneLoginJobId) return;
  const jobId = state.phoneLoginJobId;
  const status = state.phoneLoginStatus;
  const body = status === 'waiting_2fa'
    ? {two_fa: phoneLoginTwoFa.value}
    : {code: mode === 'api' ? '' : phoneLoginCode.value};
  state.phoneLoginBusy = true;
  renderPhoneLoginJob({status: 'processing', result: {message: '正在验证登录'}});
  try {
    await api(`/api/accounts/login/${encodeURIComponent(jobId)}/submit`, {
      method: 'POST',
      body: JSON.stringify(body)
    });
    await pollPhoneLogin(jobId);
  } catch (error) {
    notify(error.message, true);
    try {
      renderPhoneLoginJob(await api(`/api/tools/jobs/${encodeURIComponent(jobId)}`));
    } catch (_statusError) {
      renderPhoneLoginJob({status: 'failed', result: {message: error.message}, error: error.message});
    }
  } finally {
    state.phoneLoginBusy = false;
    if (state.phoneLoginJob) renderPhoneLoginJob(state.phoneLoginJob);
  }
}

async function startPhoneLogin(event) {
  event.preventDefault();
  if (state.phoneLoginBusy || state.phoneLoginJobId) return;
  const phone = phoneLoginPhone.value.replace(/\s+/g, '').trim();
  if (!/^\+?[0-9]{7,15}$/.test(phone)) return notify('手机号格式无效', true);
  state.phoneLoginBusy = true;
  state.phoneLoginStatus = 'processing';
  renderPhoneLoginJob({status: 'processing', result: {message: '正在发送验证码'}});
  try {
    const created = await api('/api/accounts/login/start', {
      method: 'POST',
      body: JSON.stringify({phone, code_api_url: phoneLoginCodeApi.value.trim()})
    });
    state.phoneLoginJobId = created.job_id;
    await pollPhoneLogin(state.phoneLoginJobId);
  } catch (error) {
    state.phoneLoginJobId = null;
    state.phoneLoginStatus = 'failed';
    renderPhoneLoginJob({status: 'failed', error: error.message, result: {message: error.message}});
    notify(error.message, true);
  } finally {
    state.phoneLoginBusy = false;
    if (state.phoneLoginJob) renderPhoneLoginJob(state.phoneLoginJob);
  }
}

async function probePhoneCodeSource() {
  const codeApiUrl = phoneLoginCodeApi.value.trim();
  if (!codeApiUrl) {
    notify('请先填写验证码 API 地址', true);
    phoneLoginCodeApi.focus();
    return;
  }
  phoneLoginProbe.disabled = true;
  try {
    const result = await api('/api/accounts/login/probe-code-source', {
      method: 'POST',
      body: JSON.stringify({code_api_url: codeApiUrl})
    });
    const presence = result.code_present ? '当前页面检测到验证码' : '当前页面未检测到验证码';
    const prepare = result.requires_prepare ? '，发送验证码前会自动准备' : '';
    notify(`接码链接正常：${result.provider_label || result.provider}，${presence}${prepare}`);
    phoneLoginResult.textContent = `接码链接检测：${result.provider_label || result.provider} · ${result.response_type || 'unknown'} · ${presence}${prepare}`;
  } catch (error) {
    phoneLoginResult.textContent = `接码链接检测失败：${error.message}`;
    notify(error.message, true);
  } finally {
    phoneLoginProbe.disabled = false;
  }
}

async function startPhoneBatchLogin(event) {
  event.preventDefault();
  if (state.phoneBatchBusy) return;
  const file = phoneBatchFile.files[0];
  if (file && file.size > 1024 * 1024) return notify('TXT 文件不能超过 1 MB', true);
  let fileText = '';
  try {
    fileText = file ? await file.text() : '';
  } catch (_error) {
    return notify('TXT 文件读取失败', true);
  }
  const entries = [phoneBatchEntries.value.trim(), fileText.trim()].filter(Boolean).join('\n');
  const lines = entries.split(/\r?\n/).map(line => line.trim()).filter(line => line && !line.startsWith('#'));
  if (!lines.length) return notify('请输入或选择批量账号文件', true);
  if (lines.length > 50) return notify('一次最多导入 50 个账号', true);
  if (lines.some(line => !/(----|\|)/.test(line))) return notify('请使用 手机号----API地址[----2FA] 或 手机号|API地址[|2FA] 格式', true);
  state.phoneBatchBusy = true;
  phoneBatchSubmit.disabled = true;
  try {
    const created = await api('/api/accounts/login/batch', {
      method: 'POST',
      body: JSON.stringify({entries})
    });
    const job = await pollToolJob(created.job_id, 1800);
    const result = job.result || {};
    notify(`批量转换完成：成功 ${result.succeeded || 0}，失败 ${result.failed || 0}`, job.status === 'failed' || (result.failed || 0) > 0);
    if ((result.succeeded || 0) > 0) await load();
  } catch (error) {
    notify(error.message, true);
  } finally {
    state.phoneBatchBusy = false;
    phoneBatchSubmit.disabled = false;
  }
}

async function runExistingAccountTool(tool, accountIds) {
  const labels = {two_fa: '修改 2FA', kick: '踢其他设备', prevent_recovery: '防找回', current_api: '获取 API 地址', okpay: '查询 OKPay 余额'};
  let payload = {};
  if (tool === 'two_fa') {
    const newTwoFa = document.querySelector('#tool-new-two-fa').value;
    if (!newTwoFa.trim()) throw new Error('请输入新的 2FA 密码');
    payload = {old_two_fa: document.querySelector('#tool-old-two-fa').value, new_two_fa: newTwoFa};
  }
  if (tool === 'prevent_recovery') payload = {two_fa: document.querySelector('#tool-recovery-two-fa').value};
  if (tool !== 'current_api' && !await confirmAction(labels[tool], `将按顺序处理 ${accountIds.length} 个账号。`)) return null;
  const results = [];
  for (let index = 0; index < accountIds.length; index += 1) {
    const id = accountIds[index];
    try {
      if (tool === 'current_api') {
        const response = await api(`/api/accounts/${id}/current-link`, {method: 'POST', body: '{}'});
        results.push({label: id, account_id: id, ok: true, message: 'API 地址已生成', url: response.url});
      } else {
        const action = {two_fa: 'two-fa', prevent_recovery: 'prevent-recovery'}[tool] || tool;
        const response = await executeAccountAction(action, id, payload);
        results.push({label: id, account_id: id, ok: response.ok !== false, message: response.message || '操作完成'});
      }
    } catch (error) {
      results.push({label: id, account_id: id, ok: false, message: error.message});
    }
    renderToolJob({status: 'processing', progress: {completed: index + 1, total: accountIds.length}, result: {total: accountIds.length, succeeded: results.filter(item => item.ok).length, failed: results.filter(item => !item.ok).length, results}});
  }
  const job = {status: 'complete', progress: {completed: accountIds.length, total: accountIds.length}, result: {total: accountIds.length, succeeded: results.filter(item => item.ok).length, failed: results.filter(item => !item.ok).length, results}};
  renderToolJob(job);
  return job;
}

async function runAccountTool() {
  if (state.toolRunning || cleanupBusy || joinBusy) return;
  const tool = document.querySelector('#account-tool').value;
  const accountIds = [...state.toolSelected];
  if (!accountIds.length) return notify('请选择账号', true);
  if (tool === 'join_group') {
    await joinAccountsToGroup(accountIds);
    return;
  }
  if (tool === 'clean' && document.querySelector('#clean-type').value === 'account_data') {
    await cleanAccounts(accountIds);
    return;
  }
  state.toolRunning = true;
  renderToolAccounts();
  try {
    if (['two_fa', 'kick', 'prevent_recovery', 'current_api', 'okpay'].includes(tool)) {
      const result = await runExistingAccountTool(tool, accountIds);
      if (result) notify(`账号任务完成：成功 ${result.result.succeeded}，失败 ${result.result.failed}`, result.result.failed > 0);
      return;
    }
    const options = {};
    if (tool === 'privacy') options.privacy = {
      phone: document.querySelector('#privacy-phone').value,
      last_seen: document.querySelector('#privacy-last-seen').value,
      forward: document.querySelector('#privacy-forward').value,
      profile_photo: document.querySelector('#privacy-profile-photo').value
    };
    if (tool === 'clean') options.clean_type = document.querySelector('#clean-type').value;
    const destructive = tool === 'clean' || tool === 'destroy';
    if (!await confirmAction(destructive ? '确认高影响账号任务' : '确认账号任务', `将按顺序处理 ${accountIds.length} 个账号。`)) return;
    options.confirmed = destructive;
    const created = await api('/api/tools/account-jobs', {method: 'POST', body: JSON.stringify({tool, account_ids: accountIds, options})});
    const job = await pollToolJob(created.job_id);
    const result = job.result || {};
    notify(`账号任务完成：成功 ${result.succeeded || 0}，失败 ${result.failed || 0}`, job.status === 'failed' || (result.failed || 0) > 0);
  } catch (error) {
    notify(error.message, true);
  } finally {
    state.toolRunning = false;
    renderToolAccounts();
  }
}

async function submitFileTool(event) {
  event.preventDefault();
  if (state.toolRunning) return;
  const tool = document.querySelector('#file-tool').value;
  const source = document.querySelector('input[name="file-source"]:checked')?.value || 'upload';
  const files = [...document.querySelector('#tool-files').files];
  const accountIds = [...state.fileSelected];
  if (source === 'account_library' && !accountIds.length) return notify('请选择账号库账号', true);
  if (source === 'upload' && tool !== 'check_ban' && !files.length) return notify('请选择文件', true);
  if (source === 'upload' && tool !== 'merge' && files.length > 1) return notify('当前工具一次只处理一个上传文件', true);
  if (!await confirmAction('确认文件任务', `即将执行“${document.querySelector('#file-tool').selectedOptions[0].textContent}”。`)) return;
  const options = {};
  if (tool === 'unpack') options.format = document.querySelector('#unpack-format').value;
  if (tool === 'check_ban') options.phones = document.querySelector('#ban-phones').value;
  const formData = new FormData();
  formData.append('tool', tool);
  formData.append('source', source);
  formData.append('account_ids', JSON.stringify(source === 'account_library' ? accountIds : []));
  formData.append('options', JSON.stringify(options));
  files.forEach(file => formData.append('files', file));
  state.toolRunning = true;
  document.querySelector('#run-file-tool').disabled = true;
  try {
    const created = await uploadApi('/api/tools/file-jobs', formData);
    const job = await pollToolJob(created.job_id);
    const result = job.result || {};
    notify(job.status === 'complete' ? '文件任务已完成' : (job.error || '文件任务失败'), job.status !== 'complete' || (result.failed || 0) > 0);
  } catch (error) {
    notify(error.message, true);
  } finally {
    state.toolRunning = false;
    document.querySelector('#run-file-tool').disabled = false;
  }
}

async function submitBroadcast(event) {
  event.preventDefault();
  if (state.toolRunning) return;
  const audience = document.querySelector('#broadcast-audience').value;
  const message = document.querySelector('#broadcast-message').value;
  if (!message.trim()) return notify('请输入广播内容', true);
  if (!await confirmAction('发送管理员广播', `将向“${document.querySelector('#broadcast-audience').selectedOptions[0].textContent}”发送此消息。`)) return;
  state.toolRunning = true;
  document.querySelector('#run-broadcast').disabled = true;
  try {
    const created = await api('/api/tools/broadcast-jobs', {method: 'POST', body: JSON.stringify({audience, message, confirmed: true})});
    const job = await pollToolJob(created.job_id);
    const result = job.result || {};
    notify(`广播完成：成功 ${result.succeeded || 0}，失败 ${result.failed || 0}`, job.status === 'failed' || (result.failed || 0) > 0);
  } catch (error) {
    notify(error.message, true);
  } finally {
    state.toolRunning = false;
    document.querySelector('#run-broadcast').disabled = false;
  }
}

thead.addEventListener('change', event => {
  const selectAll = event.target.closest('#select-all');
  if (!selectAll) return;
  accountRows().forEach(item => {
    const id = String(item.id);
    if (selectAll.checked) state.selected.add(id);
    else state.selected.delete(id);
  });
  renderAccounts();
});

tbody.addEventListener('change', event => {
  const checkbox = event.target.closest('.account-select');
  if (!checkbox) return;
  if (checkbox.checked) state.selected.add(checkbox.dataset.id);
  else state.selected.delete(checkbox.dataset.id);
  updateBatchControls();
});

tbody.addEventListener('click', async event => {
  const button = event.target.closest('button[data-action]');
  if (!button) return;
  const {action, id} = button.dataset;
  button.disabled = true;
  let reloadAfter = false;
  try {
    if (action === 'set-group') await openGroupAssignment([id]);
    if (action === 'check') {
      reloadAfter = true;
      await executeAccountAction(action, id);
      notify('账号检查已完成');
    }
    if (action === 'okpay') {
      reloadAfter = true;
      const result = await executeAccountAction(action, id);
      notify(result.message || (result.ok ? 'OKPay 余额查询已完成' : 'OKPay 余额查询失败'), !result.ok);
    }
    if (action === 'kick') {
      if (!await confirmAction('踢除其他设备', `账号 ${id} 的其他 Telegram 授权设备会被立即退出。`)) return;
      reloadAfter = true;
      const result = await executeAccountAction(action, id);
      notify(result.message || (result.ok ? '踢设备已完成' : '踢设备失败'), !result.ok);
    }
    if (action === 'periodic-kick') {
      const item = state.accounts.find(account => String(account.id) === id);
      if (!item) throw new Error('账号不存在');
      const payload = await periodicKickInput(item);
      if (!payload) return;
      reloadAfter = true;
      await api(`/api/accounts/${id}/periodic-kick`, {
        method: 'PATCH',
        body: JSON.stringify(payload)
      });
      notify(`账号周期踢设备已${payload.enabled ? '开启' : '关闭'}`);
    }
    if (action === 'two-fa' || action === 'prevent-recovery') {
      const payload = await operationInput(action, id);
      if (!payload) return;
      reloadAfter = true;
      const result = await executeAccountAction(action, id, payload);
      notify(result.message || (result.ok ? '操作已完成' : '操作失败'), !result.ok);
    }
    if (action === 'export-material') {
      if (!await confirmAction('导出 Session/JSON', `将导出账号 ${id} 当前在 Supabase 中保存的最新 Session 和 JSON。`)) return;
      const created = await api('/api/tools/account-jobs', {method: 'POST', body: JSON.stringify({tool: 'export_material', account_ids: [id], options: {}})});
      const job = await pollToolJob(created.job_id);
      notify(job.status === 'complete' ? 'Session/JSON 已准备好，请在任务结果中下载' : (job.error || 'Session/JSON 导出失败'), job.status !== 'complete');
    }
    if (action === 'clean-account') await cleanAccounts([id]);
    if (action === 'open-api') {
      await openCurrentApi(id);
      notify('API 页面已在新窗口打开');
    }
    if (action === 'rotate') {
      reloadAfter = true;
      const result = await api(`/api/accounts/${id}/rotate-link`, {method: 'POST', body: '{}'});
      document.querySelector('#new-link').value = result.url;
      document.querySelector('#link-dialog').showModal();
    }
    if (action === 'note') {
      const item = state.accounts.find(account => String(account.id) === id);
      if (!item) throw new Error('账号不存在');
      const note = await noteInput(item);
      if (note === null) return;
      reloadAfter = true;
      await api(`/api/accounts/${id}/note`, {method: 'PATCH', body: JSON.stringify({note})});
      notify(note.trim() ? '账号备注已保存' : '账号备注已清除');
    }
    if (action === 'delete') {
      if (!await confirmAction('删除账号', `账号 ${id} 的加密 session 和访问链接将永久删除。`)) return;
      reloadAfter = true;
      await api(`/api/accounts/${id}`, {method: 'DELETE', body: JSON.stringify({confirm: id})});
      notify('账号已删除');
    }
    if (action === 'user-status') {
      reloadAfter = true;
      await api(`/api/users/${id}`, {method: 'PATCH', body: JSON.stringify({status: button.dataset.status})});
      notify('用户权限已更新');
    }
  } catch (error) {
    notify(error.message, true);
  } finally {
    button.disabled = false;
    if (reloadAfter) await load();
  }
});

document.querySelector('#tool-account-list').addEventListener('change', event => {
  const checkbox = event.target.closest('.tool-account-checkbox');
  if (!checkbox) return;
  if (checkbox.checked) state.toolSelected.add(checkbox.value);
  else state.toolSelected.delete(checkbox.value);
  renderToolAccounts();
});
document.querySelector('#select-tool-accounts').addEventListener('click', () => {
  const allSelected = state.accounts.length > 0 && state.accounts.every(item => state.toolSelected.has(String(item.id)));
  state.toolSelected = allSelected ? new Set() : new Set(state.accounts.map(item => String(item.id)));
  document.querySelector('#select-tool-accounts').textContent = allSelected ? '全选' : '取消全选';
  renderToolAccounts();
});
document.querySelector('#file-account-list').addEventListener('change', event => {
  const checkbox = event.target.closest('.file-account-checkbox');
  if (!checkbox) return;
  if (checkbox.checked) state.fileSelected.add(checkbox.value);
  else state.fileSelected.delete(checkbox.value);
  renderFileAccounts();
});
document.querySelector('#select-file-accounts').addEventListener('click', () => {
  const allSelected = state.accounts.length > 0 && state.accounts.every(item => state.fileSelected.has(String(item.id)));
  state.fileSelected = allSelected ? new Set() : new Set(state.accounts.map(item => String(item.id)));
  renderFileAccounts();
});
document.querySelector('#account-tool').addEventListener('change', updateAccountToolOptions);
document.querySelector('#run-account-tool').addEventListener('click', runAccountTool);
phoneLoginForm.addEventListener('submit', startPhoneLogin);
phoneLoginProbe.addEventListener('click', probePhoneCodeSource);
phoneLoginSubmitCode.addEventListener('click', () => submitPhoneLogin('manual'));
phoneLoginFetchCode.addEventListener('click', () => submitPhoneLogin('api'));
phoneLoginSubmitTwoFa.addEventListener('click', () => submitPhoneLogin('manual'));
phoneLoginCodeApi.addEventListener('input', () => {
  if (state.phoneLoginJob) renderPhoneLoginJob(state.phoneLoginJob);
});
phoneBatchForm.addEventListener('submit', startPhoneBatchLogin);
document.querySelector('#file-tool').addEventListener('change', updateFileToolOptions);
document.querySelector('#file-source-field').addEventListener('change', updateFileToolOptions);
document.querySelector('#file-tool-form').addEventListener('submit', submitFileTool);
document.querySelector('#broadcast-form').addEventListener('submit', submitBroadcast);
document.querySelector('#tools-refresh').addEventListener('click', load);
proxyImportForm.addEventListener('submit', submitProxyImport);
proxySampleButton.addEventListener('click', sampleTestProxies);
proxyClearButton.addEventListener('click', clearAllProxies);
document.querySelector('#proxy-refresh-status').addEventListener('click', load);
document.querySelector('#proxy-configure-automation').addEventListener('click', async () => {
  try { state.capabilities = await api('/api/capabilities'); openAutomationSettings(); }
  catch (error) { notify(error.message, true); }
});
proxySearch.addEventListener('input', event => {
  state.proxyQuery = event.target.value;
  state.proxyPage = 1;
  renderProxies();
});
proxyTableBody.addEventListener('change', event => {
  const checkbox = event.target.closest('input[data-proxy-action="toggle"]');
  if (checkbox) updateProxy(checkbox.dataset.id, checkbox.checked, checkbox);
});
proxyTableBody.addEventListener('click', event => {
  const button = event.target.closest('button[data-proxy-action="delete"]');
  if (button) removeProxy(button.dataset.id, button.dataset.endpoint, button);
});
document.querySelector('#proxy-prev').addEventListener('click', () => {state.proxyPage -= 1; renderProxies();});
document.querySelector('#proxy-next').addEventListener('click', () => {state.proxyPage += 1; renderProxies();});

document.querySelectorAll('.tab').forEach(button => button.addEventListener('click', () => navigateToView(button.dataset.view)));
document.querySelector('#capability-search').addEventListener('input', renderCapabilities);
document.querySelector('#capability-refresh').addEventListener('click', () => {if (!capabilityBusy) load();});
document.querySelector('#capability-filters').addEventListener('click', event => {
  const button = event.target.closest('[data-control-group]');
  if (button) {capabilityGroup = button.dataset.controlGroup; renderCapabilities();}
});
capabilitiesSummary.addEventListener('change', event => {
  if (event.target.matches('[data-control-key]')) changeCapability(event.target);
});
capabilitiesSummary.addEventListener('click', event => {
  const button = event.target.closest('[data-open-feature]');
  if (button && !button.disabled) openCapability(button.dataset.openFeature).catch(error => notify(error.message, true));
});
groupFilter.addEventListener('click', event => {
  const button = event.target.closest('[data-group-filter]');
  if (!button || button.disabled || !state.groupsReady || groupBusy) return;
  state.groupFilter = button.dataset.groupFilter;
  state.selected.clear();
  renderAccounts();
});
document.querySelector('#manage-account-groups').addEventListener('click', async () => {
  if (groupBusy) return;
  try {
    state.accountGroups = await api('/api/account-groups');
    renderAccounts();
    renderGroupManager();
    groupDialog.showModal();
  } catch (error) {notify(error.message, true);}
});
document.querySelector('#close-account-groups').addEventListener('click', () => groupDialog.close());
document.querySelector('#create-account-group').addEventListener('submit', async event => {
  event.preventDefault();
  const field = document.querySelector('#new-account-group');
  if (await saveGroupChange('create', {name: field.value})) field.value = '';
});
document.querySelector('#account-groups-list').addEventListener('click', async event => {
  const button = event.target.closest('[data-group-action]');
  if (!button || groupBusy) return;
  const row = button.closest('[data-group-id]');
  const group_id = row.dataset.groupId;
  const action = button.dataset.groupAction;
  const revision = state.accountGroups.revision;
  if (action === 'delete') {
    const name = state.accountGroups.groups.find(group => group.id === group_id)?.name || '';
    if (!await confirmAction('删除分组', `删除“${name}”后，组内账号将移至未分组，账号数据会保留。`)) return;
  }
  await saveGroupChange(action, {group_id, name: row.querySelector('input').value}, revision);
});
document.querySelector('#cancel-assign-account-group').addEventListener('click', () => assignGroupDialog.close());
document.querySelector('#assign-account-group-form').addEventListener('submit', async event => {
  event.preventDefault();
  if (!groupAssignment) return;
  if (await saveGroupChange('assign', {account_ids: groupAssignment.ids, group_id: document.querySelector('#assign-account-group').value}, groupAssignment.revision)) {
    groupAssignment = null;
    assignGroupDialog.close();
  }
});
[groupDialog, assignGroupDialog].forEach(dialog => dialog.addEventListener('cancel', event => {if (groupBusy) event.preventDefault();}));
document.querySelectorAll('.segment').forEach(button => button.addEventListener('click', () => {
  state.status = button.dataset.status;
  document.querySelectorAll('.segment').forEach(item => item.classList.toggle('active', item === button));
  renderAccounts();
}));
document.querySelector('#search').addEventListener('input', event => {state.query = event.target.value; renderAccounts();});
batchAction.addEventListener('change', () => updateBatchControls());
batchButton.addEventListener('click', runBatchOperation);
checkAllButton.addEventListener('click', checkAllAccounts);
importButton.addEventListener('click', () => {resetImportDialog(); importDialog.showModal(); refreshIcons();});
importSource.addEventListener('change', updateImportSource);
document.querySelector('#import-mode').addEventListener('change', event => {
  document.querySelector('#import-two-fa-field').hidden = importSource.value === 'phone_api' || event.target.value !== 'manual';
});
document.querySelector('#cancel-import').addEventListener('click', () => importDialog.close());
importForm.addEventListener('submit', submitImport);
configureAutomation.addEventListener('click', openAutomationSettings);
function dismissAutomationSettings() {
  if (!saveAutomation.disabled) automationDialog.close('cancel');
}
document.querySelector('#cancel-automation').addEventListener('click', dismissAutomationSettings);
document.querySelector('#close-automation').addEventListener('click', dismissAutomationSettings);
automationDialog.addEventListener('cancel', event => {if (saveAutomation.disabled) event.preventDefault();});
let automationBackdropPress = false;
function isAutomationBackdrop(event) {
  const bounds = automationDialog.getBoundingClientRect();
  return event.target === automationDialog && (
    event.clientX < bounds.left || event.clientX > bounds.right ||
    event.clientY < bounds.top || event.clientY > bounds.bottom
  );
}
automationDialog.addEventListener('pointerdown', event => {
  automationBackdropPress = event.isPrimary && event.button === 0 && isAutomationBackdrop(event);
});
automationDialog.addEventListener('pointercancel', () => {automationBackdropPress = false;});
automationDialog.addEventListener('close', () => {automationBackdropPress = false;});
automationDialog.addEventListener('click', event => {
  // Both ends must stay on the backdrop so dragging out of a field does not dismiss it.
  const dismiss = automationBackdropPress && isAutomationBackdrop(event);
  automationBackdropPress = false;
  if (dismiss && !saveAutomation.disabled) automationDialog.close('cancel');
});
automationForm.addEventListener('submit', submitAutomationSettings);
const joinGroupDialog = document.querySelector('#join-group-dialog');
let joinBackdropPress = false;
function isJoinBackdrop(event) {
  const rect = joinGroupDialog.getBoundingClientRect();
  return event.target === joinGroupDialog && (event.clientX < rect.left || event.clientX > rect.right || event.clientY < rect.top || event.clientY > rect.bottom);
}
joinGroupDialog.addEventListener('pointerdown', event => {joinBackdropPress = isJoinBackdrop(event);});
joinGroupDialog.addEventListener('pointercancel', () => {joinBackdropPress = false;});
joinGroupDialog.addEventListener('close', () => {joinBackdropPress = false;});
joinGroupDialog.addEventListener('click', event => {
  const dismiss = joinBackdropPress && isJoinBackdrop(event);
  joinBackdropPress = false;
  if (dismiss) joinGroupDialog.close('cancel');
});
document.querySelector('#refresh').addEventListener('click', load);
document.querySelector('#workspace-refresh').addEventListener('click', load);
document.querySelector('#copy-link').addEventListener('click', async () => {await navigator.clipboard.writeText(document.querySelector('#new-link').value); notify('链接已复制');});
document.querySelector('#logout').addEventListener('click', async () => {await api('/auth/logout', {method: 'POST', body: '{}'}); window.location.assign('/login');});
function updateClock() {
  document.querySelector('#clock').textContent = new Date().toLocaleString('zh-CN', {hour12: false});
}
updateClock();
setInterval(updateClock, 1000);
setInterval(refreshProxyAutomation, 30000);
refreshIcons();
load();
