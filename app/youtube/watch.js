// On youtube.com: says what's playing, and plays or pauses when asked.
// Inside the player page it hands over small pictures of the video. Ads play as they normally do.
const page = location.pathname === '/watch';
const id = new URLSearchParams(location.search).get('v');
const video = () => document.querySelector('#movie_player video');
const ad = () => !!document.querySelector('#movie_player.ad-showing');

function tell(more) {
  if (!page) return;
  const v = video();
  const title = document.title.replace(/^\(\d+\) /, '').replace(/ - YouTube$/, '');
  chrome.runtime.sendMessage({ id, playing: !!v && !v.paused, title, at: v && !ad() ? v.currentTime : null, length: v && !ad() ? v.duration : null, ...more }).catch(() => {});
}

// A screenshot of the whole TV holds the Pi's display up for a fifth of a second. This doesn't.
async function frame(give) {
  const v = video();
  if (!v || !v.videoWidth) return;
  const canvas = new OffscreenCanvas(480, 270), size = Math.min(480 / v.videoWidth, 270 / v.videoHeight), w = v.videoWidth * size, h = v.videoHeight * size;
  const pen = canvas.getContext('2d', { alpha: false });
  pen.drawImage(v, (480 - w) / 2, (270 - h) / 2, w, h);
  const file = new FileReader();
  const { droppedVideoFrames: dropped, totalVideoFrames: all } = v.getVideoPlaybackQuality();
  file.onload = () => give({ frame: file.result.split(',')[1], dropped, all });
  file.readAsDataURL(await canvas.convertToBlob({ type: 'image/jpeg', quality: .6 }));
}

// The player page asks its own video directly.
if (!page) addEventListener('message', e => {
  if (e.source === parent && /^http:\/\/localhost(:\d+)?$/.test(e.origin) && e.data && e.data.wantFrame) frame(answer => parent.postMessage(answer, e.origin));
});

// Says whether an ad is still moving, so the player page can tell when one hangs.
let adAt = null;
setInterval(() => {
  const v = video();
  if (!v || !ad()) { adAt = null; return; }
  const beat = { ad: true, moving: v.currentTime !== adAt };
  adAt = v.currentTime;
  if (page) return chrome.runtime.sendMessage({ id, ...beat }).catch(() => {});
  const above = location.ancestorOrigins[0] || '';
  if (/^http:\/\/localhost(:\d+)?$/.test(above)) parent.postMessage(beat, above);
}, 1000);

chrome.runtime.onMessage.addListener(m => {
  if (m.frame === true) { frame(answer => chrome.runtime.sendMessage(answer).catch(() => {})); return; }
  if (!page) return;
  const v = video();
  if (v && m.cmd === 'play') v.play();
  if (v && m.cmd === 'pause') v.pause();
  if (v && m.cmd === 'seek' && !ad()) v.currentTime = m.to;
});

for (const type of ['play', 'pause', 'playing', 'seeked']) document.addEventListener(type, () => tell(), true);
// Hand back when the video ends, before YouTube moves on to one of its own picks. An ad's end can arrive just after
// YouTube stops calling it an ad, so then it only counts if the video itself had reached its end.
let adSeen = 0, over = false;
document.addEventListener('timeupdate', () => {
  const v = video();
  if (ad()) adSeen = Date.now();
  else if (v && Date.now() - adSeen > 1500) over = v.duration - v.currentTime < 2;
}, true);
document.addEventListener('ended', () => {
  if (ad()) adSeen = Date.now();
  else if (over || Date.now() - adSeen > 3000) tell({ ended: true });
}, true);
// An ad after the video leaves nothing playing, so nothing ends
setInterval(() => { const v = video(); if (v && over && !ad() && adSeen && Date.now() - adSeen > 3000 && (v.paused || v.ended)) { over = false; tell({ ended: true }); } }, 1000);
setInterval(tell, 5000);
