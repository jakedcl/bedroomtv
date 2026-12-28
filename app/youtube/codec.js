// On YouTube's own pages: the Pi can only decode H.264 in hardware, and 720p in anything else drops a third of the
// frames. So YouTube is told that's all this browser plays. It has every video in H.264 up to 1080p.
(() => {
  const soft = type => /vp0?[89]|av01|av1|hev1|hvc1/i.test(type || '');
  const supported = MediaSource.isTypeSupported.bind(MediaSource);
  MediaSource.isTypeSupported = type => !soft(type) && supported(type);
  const play = HTMLMediaElement.prototype.canPlayType;
  HTMLMediaElement.prototype.canPlayType = function (type) { return soft(type) ? '' : play.call(this, type); };
  if (!navigator.mediaCapabilities) return;
  const info = navigator.mediaCapabilities.decodingInfo.bind(navigator.mediaCapabilities);
  navigator.mediaCapabilities.decodingInfo = async asked => {
    const answer = await info(asked);
    return soft(asked && asked.video && asked.video.contentType)
      ? { configuration: asked, supported: false, smooth: false, powerEfficient: false, keySystemAccess: null } : answer;
  };
})();
