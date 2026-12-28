// On the player page: passes its messages on, and youtube.com's messages back.
const here = location.origin;
addEventListener('message', e => {
  if (e.source === window && e.data && e.data.toSite) chrome.runtime.sendMessage(e.data.toSite);
});
chrome.runtime.onMessage.addListener(m => { postMessage({ fromSite: m }, here); });
postMessage({ fromSite: { ready: true } }, here);
