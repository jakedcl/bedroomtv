// Carries messages between the player page and a youtube.com tab.
// The TV clears the browser's saved copy of this file each time the player starts, or it would keep running the old one.
const tabs = url => chrome.tabs.query({ url });
const watch = () => tabs('https://www.youtube.com/*');
// Your own page from the guide: the only tab that's neither the player page nor YouTube
const at = t => t.pendingUrl || t.url || '';
const mine = async () => (await tabs()).filter(t => !/^(http:\/\/localhost[:/]|https:\/\/www\.youtube\.com\/)/.test(at(t)));

const handle = async (m, sender) => {
  if (sender.url.startsWith('https://www.youtube.com/')) {
    for (const t of await tabs('http://localhost/*')) chrome.tabs.sendMessage(t.id, m).catch(() => {});
    return;
  }
  if ('page' in m) {
    const old = await mine();
    if (m.page && old.length) await chrome.tabs.update(old[0].id, { url: m.page, active: true });
    else if (m.page) {
      await chrome.tabs.update(sender.tab.id, { autoDiscardable: false });
      await chrome.tabs.create({ url: m.page, openerTabId: sender.tab.id });
    } else {
      if (old.some(t => t.active)) await chrome.tabs.update(sender.tab.id, { active: true });
      for (const t of old) await chrome.tabs.remove(t.id).catch(() => {});
    }
    return chrome.tabs.sendMessage(sender.tab.id, { page: !!m.page });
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
};
// One at a time, so opening one tab and closing another can't cross.
let last = Promise.resolve();
chrome.runtime.onMessage.addListener((m, sender) => { last = last.then(() => handle(m, sender)).catch(e => console.error(e)); });

// With a mouse there's no knob to come back with, so right-click has a way out of your own page.
chrome.contextMenus.removeAll(() => chrome.contextMenus.create({ id: 'back', title: 'Back to the TV guide', contexts: ['all'], documentUrlPatterns: ['https://*/*'] }));
chrome.contextMenus.onClicked.addListener(async () => { for (const tab of await tabs('http://localhost/*')) last = last.then(() => handle({ page: false }, { url: tab.url, tab })).catch(e => console.error(e)); });
