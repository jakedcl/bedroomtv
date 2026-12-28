// Carries messages between the player page and a youtube.com tab.
// The TV clears the browser's saved copy of this file each time the player starts, or it would keep running the old one.
const tabs = url => chrome.tabs.query({ url });
const watch = () => tabs('https://www.youtube.com/*');

chrome.runtime.onMessage.addListener(async (m, sender) => {
  if (sender.url.startsWith('https://www.youtube.com/')) {
    for (const t of await tabs('http://localhost/*')) chrome.tabs.sendMessage(t.id, m).catch(() => {});
    return;
  }
  const [open] = await watch();
  if (m.hide) {  // the guide goes in front, and the video stays as it is
    if (open) await chrome.tabs.update(open.id, { autoDiscardable: false });
    await chrome.tabs.update(sender.tab.id, { active: true });
  } else if (m.show && open) {
    await chrome.tabs.update(open.id, { active: true });
  } else if (m.open || m.show) {
    const url = 'https://www.youtube.com/watch?v=' + encodeURIComponent(m.open || m.show) + (m.from > 0 ? '&t=' + Math.floor(m.from) + 's' : '');
    if (open) chrome.tabs.update(open.id, { url, active: true });
    else chrome.tabs.create({ url });
  } else if (m.close) {
    await chrome.tabs.update(sender.tab.id, { active: true });
    for (const t of await watch()) chrome.tabs.remove(t.id);
  } else if (open) {
    chrome.tabs.sendMessage(open.id, m).catch(() => {});
  }
});
