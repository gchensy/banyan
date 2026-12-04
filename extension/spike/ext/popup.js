const buttons = [...document.querySelectorAll('button[data-url]')];
for (const b of buttons) b.onclick = () => chrome.tabs.create({ url: b.dataset.url, active: false });
document.getElementById('all').onclick = () => buttons.forEach((b) => chrome.tabs.create({ url: b.dataset.url, active: false }));
chrome.runtime.sendMessage({ type: 'ping' }).then((clients) => {
  const el = document.getElementById('status');
  if (!clients || clients.__error) el.textContent = '本地 spike 服务没连上（127.0.0.1:8021）';
  else el.textContent = `已连上本地 spike 服务；在线页面 ${clients.length} 个`;
});
