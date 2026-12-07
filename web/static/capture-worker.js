// The selected tab supplies video frames even when focus returns to the game.
self.onmessage = async ({data}) => {
  let reader;
  try {
    const stream = data.stream || new MediaStreamTrackProcessor({track: data.track, maxBufferSize: 1}).readable;
    reader = stream.getReader();
  } catch {
    self.postMessage({fallback: true});
    return;
  }
  const canvas = new OffscreenCanvas(1, 1);
  const ctx = canvas.getContext("2d", {alpha: false});
  let previous = -Infinity;
  let lastFrame = performance.now();
  // Some browsers emit frames only when the shared surface changes. Switch to
  // sampling the live track if a static surface stops delivering video frames.
  const stallTimer = setInterval(() => {
    if (performance.now() - lastFrame > 1800) {
      clearInterval(stallTimer);
      self.postMessage({fallback: true});
    }
  }, 500);
  let seq = 0;
  try {
    while (true) {
      const {done, value: frame} = await reader.read();
      if (done) break;
      try {
        const now = performance.now();
        lastFrame = now;
        if (now - previous < 245) continue;
        previous = now;
        const scale = Math.min(1, 2560/Math.max(frame.displayWidth, frame.displayHeight));
        const width = Math.max(1, Math.round(frame.displayWidth*scale));
        const height = Math.max(1, Math.round(frame.displayHeight*scale));
        if (canvas.width !== width || canvas.height !== height) {
          canvas.width = width;
          canvas.height = height;
        }
        ctx.drawImage(frame, 0, 0, width, height);
      } finally { frame.close(); }
      const blob = await canvas.convertToBlob({type: "image/jpeg", quality: .97});
      const image = new FileReaderSync().readAsDataURL(blob);
      const response = await fetch("/api/live/frame", {method:"POST",
        headers:{"Content-Type":"application/json","X-GTO-Session":data.token},
        body:JSON.stringify({run:data.run, owner:data.owner, seq:++seq, image})});
      if (!response.ok) throw new Error((await response.json()).error || "网页采集已暂停。");
    }
  } catch (error) {
    self.postMessage({error:error.message});
  } finally {
    clearInterval(stallTimer);
    await reader.cancel().catch(() => {});
  }
};
